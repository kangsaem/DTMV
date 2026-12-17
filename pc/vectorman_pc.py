"""Vector Man PC 엔진.

내 PC 안에서만 접속되는 작은 서버(127.0.0.1)를 띄우고 브라우저에 Vector Man 화면을 연다.
AI(인물 마스크)는 이 프로그램이 ONNX Runtime 으로 계산한다. GPU = DirectML(엔비디아·AMD·인텔), 안 되면 CPU.
벡터 계산·브러시·저장은 화면(브라우저)이 그대로 한다.

  /               화면 (app/vectorman.html)
  /vendor/...     화면이 쓰는 라이브러리 (인터넷 없이)
  /api/info       엔진 상태 {ready, loading, error, device, model, size}
  /api/infer      POST 사진(PNG, 모델 크기 정사각) → 마스크 uint8 (size×size), 헤더 X-Mask-Size
  /api/sam/embed  POST 사진(PNG, 긴 변 1024 이하) → 헤더 X-Sam-Id (사람 지정 MobileSAM 인코더, CPU, 최근 8장 기억)
  /api/sam/mask   POST JSON {id, coords, labels} → 로짓 float32 256×256 (410 = id 잊음 → embed 다시)

모델: 실행 파일 옆 models/ 폴더의 첫 .onnx (없으면 화면에 안내).
"""
import io
import os
import json
import socket
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image

HOST = "127.0.0.1"
PORTS = range(8765, 8786)
FROZEN = getattr(sys, "frozen", False)
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))          # 함께 묶인 화면·라이브러리
APP = Path(sys.executable).parent if FROZEN else Path(__file__).parent  # 실행 파일 폴더 (models/)
VERSION = (RES / "app" / "VERSION").read_text().strip() if (RES / "app" / "VERSION").is_file() else "dev"
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


for _s in (sys.stdout, sys.stderr):   # 창 없이(파이프) 실행될 때 한글 출력 오류 방지
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def cp949(e):
    """한글 윈도우: ONNX Runtime 오류 메시지가 cp949 바이트라 utf-8 해독 오류로 가려짐 → 원문 복원"""
    b = getattr(e, "object", b"")
    for enc in ("cp949", "utf-8"):
        try:
            return b.decode(enc, errors="replace")
        except Exception:
            pass
    return repr(b)


def errtext(e, n=600):
    if isinstance(e, UnicodeDecodeError):
        s = "AI 엔진 오류: " + cp949(e)
    else:
        try:
            s = str(e)
        except Exception:
            s = repr(e)
    return " ".join(s.split())[:n]


def to_fp32(path):
    """fp16 모델 → fp32 (메모리 안에서). DirectML 일부 환경의 fp16 실행 오류(887A0001) 회피 · CPU 도 fp32 가 빠름"""
    import onnx
    from onnx import TensorProto, numpy_helper
    F16, F32 = TensorProto.FLOAT16, TensorProto.FLOAT
    m = onnx.load(str(path))

    def fix_tensor(tp):
        if tp.data_type == F16:
            a = numpy_helper.to_array(tp).astype(np.float32)
            tp.CopyFrom(numpy_helper.from_array(a, tp.name))

    def fix_type(vi):
        tt = vi.type.tensor_type
        if tt.elem_type == F16:
            tt.elem_type = F32

    def fix_graph(g):
        for tp in g.initializer:
            fix_tensor(tp)
        for vi in list(g.input) + list(g.output) + list(g.value_info):
            fix_type(vi)
        for nd in g.node:
            for at in nd.attribute:
                if at.name in ("to", "dtype") and at.type == onnx.AttributeProto.INT and at.i == F16:
                    at.i = F32
                if at.type == onnx.AttributeProto.TENSOR:
                    fix_tensor(at.t)
                for tp in at.tensors:
                    fix_tensor(tp)
                if at.type == onnx.AttributeProto.GRAPH:
                    fix_graph(at.g)
                for sg in at.graphs:
                    fix_graph(sg)

    fix_graph(m.graph)
    return m.SerializeToString()


def is_fp16(path):
    import onnx
    m = onnx.load(str(path), load_external_data=False)
    return any(tp.data_type == onnx.TensorProto.FLOAT16 for tp in m.graph.initializer[:50])


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Engine:
    def __init__(self):
        self.sess = None
        self.state = {"ready": False, "loading": True, "error": "", "device": "", "model": "", "size": 0, "version": VERSION}
        self.lock = threading.Lock()

    def find_model(self):
        for d in (APP / "models", APP.parent / "models", RES / "models"):
            if d.is_dir():
                ms = sorted(d.glob("*.onnx"))
                if ms:
                    return ms[0]
        return None

    # 시도 순서 (v0.8.5): DirectML fp32 → DirectML fp16 → DirectML fp32 안전 모드 → CPU fp32 → CPU 원본
    #  4090 에서 fp16 + DirectML 이 887A0001 로 실패 → fp32 변환본 먼저. 각 GPU 설정은 시작할 때 시험 계산으로 확인
    CONFIGS = [("dml", "32", "DirectML (GPU · fp32)"), ("dml", "16", "DirectML (GPU · fp16)"), ("dml-safe", "32", "DirectML (GPU · fp32 안전 모드)"),
               ("cpu", "32", "CPU (fp32)"), ("cpu", "16", "CPU")]

    def model_bytes(self, prec):
        """prec '32' = fp32 (fp16 모델이면 변환해 캐시), '16' = 원본 파일"""
        if prec == "16" or not self.fp16:
            return str(self.path)
        if self.fp32 is None:
            t = time.time()
            self.fp32 = to_fp32(self.path)
            log(f"fp32 변환 {time.time() - t:.1f}초 · {len(self.fp32) / 1e6:.0f}MB")
        return self.fp32

    def make(self, kind, prec):
        import onnxruntime as ort

        class Sess(ort.InferenceSession):   # ONNX Runtime 의 '조용히 CPU 로 바꾸기' 끄고, 한글 오류 원문을 살림
            def _create_inference_session(self, *a, **k):
                self._enable_fallback = False
                try:
                    return super()._create_inference_session(*a, **k)
                except UnicodeDecodeError as e:
                    raise RuntimeError(cp949(e)) from None

        so = ort.SessionOptions()
        so.log_severity_level = 3
        if kind.startswith("dml"):
            so.enable_mem_pattern = False                                   # DirectML 필수 조건
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            if kind == "dml-safe":
                so.add_session_config_entry("ep.dml.disable_graph_fusion", "1")
                so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
            prov = ["DmlExecutionProvider", "CPUExecutionProvider"]
        else:
            prov = ["CPUExecutionProvider"]
        sess = Sess(self.model_bytes(prec), so, providers=prov)
        if kind.startswith("dml") and sess.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("DirectML 사용 불가")
        if kind.startswith("dml") and not os.environ.get("VMAN_NO_WARMUP"):   # 시험 계산: 실패하는 설정은 사진 받기 전에 걸러냄
            i = sess.get_inputs()[0]
            n = int(i.shape[-1]) if isinstance(i.shape[-1], int) else 1024
            t = time.time()
            sess.run(None, {i.name: np.zeros((1, 3, n, n), np.float16 if "float16" in i.type else np.float32)})
            log(f"시험 계산 통과 {time.time() - t:.1f}초")
        return sess

    def next_session(self, start):
        """start 번째 설정부터 차례로 세션 만들기. 성공한 번호 반환"""
        import onnxruntime as ort
        avail = ort.get_available_providers()
        for i in range(start, len(self.CONFIGS)):
            kind, prec, label = self.CONFIGS[i]
            if kind.startswith("dml") and ("DmlExecutionProvider" not in avail or "--cpu" in sys.argv):
                continue
            if prec == "32" and not self.fp16 and any(c[0] == kind and c[1] == "16" for c in self.CONFIGS):
                continue   # 원래 fp32 모델이면 fp16 설정과 같은 것 → fp32 줄은 건너뜀
            try:
                self.sess = None
                self.sess = self.make(kind, prec)
                self.cfg = i
                self.state["device"] = label
                log("엔진:", label)
                return i
            except Exception as e:
                log("엔진 시작 실패:", label, "-", errtext(e))
                if "--debug" in sys.argv:
                    traceback.print_exc()
        raise RuntimeError("AI 엔진을 시작하지 못했습니다.")

    def load(self):
        try:
            self.path = self.find_model()
            if not self.path:
                raise FileNotFoundError("models 폴더에 모델 파일(.onnx)이 없습니다.")
            self.state["model"] = self.path.name
            log("모델:", self.path)
            self.fp16, self.fp32 = is_fp16(self.path), None
            try:
                import onnxruntime as ort
                log("ONNX Runtime", ort.__version__, "·", ", ".join(ort.get_available_providers()))
            except Exception:
                pass
            self.next_session(0)
            if not self.CONFIGS[self.cfg][1] == "32":
                self.fp32 = None   # 안 쓰는 fp32 사본은 메모리에서 내림
            inp = self.sess.get_inputs()[0]
            self.in_name, self.in_type = inp.name, inp.type
            shape = [d if isinstance(d, int) else 1024 for d in inp.shape]
            self.size = int(shape[-1])
            self.state.update(ready=True, size=self.size)
            log(f"준비됨 · {self.state['device']} · 입력 {self.size}px · {self.in_type}")
        except Exception as e:
            self.state["error"] = errtext(e)
            log("오류:", self.state["error"])
        finally:
            self.state["loading"] = False

    def run(self, x):
        """계산 중 실패하면 다음 설정으로 세션을 다시 만들어 같은 사진을 재시도"""
        while True:
            try:
                if os.environ.get("VMAN_TEST_FAIL") == self.CONFIGS[self.cfg][2]:   # 테스트용: 이 설정에서 일부러 실패
                    raise RuntimeError("test failure")
                return self.sess.run(None, {self.in_name: x})[0]
            except Exception as e:
                log("계산 실패:", self.state["device"], "-", errtext(e))
                if self.cfg >= len(self.CONFIGS) - 1:
                    raise RuntimeError("계산 실패: " + errtext(e))
                self.state["ready"] = False
                self.next_session(self.cfg + 1)
                self.state["ready"] = True
                log("다른 설정으로 다시 시도:", self.state["device"])

    def infer(self, data):
        S = self.size
        img = Image.open(io.BytesIO(data)).convert("RGB")
        if img.size != (S, S):
            img = img.resize((S, S), Image.Resampling.BILINEAR)
        x = (np.asarray(img, np.float32) / 255.0 - MEAN) / STD
        x = x.transpose(2, 0, 1)[None]
        if "float16" in self.in_type:
            x = x.astype(np.float16)
        t = time.time()
        with self.lock:
            out = self.run(x)
        a = np.asarray(out, np.float32).reshape(out.shape[-2], out.shape[-1])
        if a.min() < -0.01 or a.max() > 1.01:   # 시그모이드가 그래프 밖에 있는 모델
            a = 1 / (1 + np.exp(-a))
        if a.shape != (S, S):
            a = np.asarray(Image.fromarray(a).resize((S, S), Image.Resampling.BILINEAR))
        log(f"처리 {time.time() - t:.2f}초")
        return (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8).tobytes(), S


ENGINE = Engine()


class Sam:
    """사람 지정(v0.9.7): MobileSAM 인코더·디코더(app/sam/). 작아서 CPU 로 계산(GPU 엔진과 별개)."""
    MEAN = np.array([123.675, 116.28, 103.53], np.float32)
    STD = np.array([58.395, 57.12, 57.375], np.float32)

    def __init__(self):
        self.lock = threading.Lock()
        self.enc = self.dec = None
        self.cache = {}   # id → 임베딩 (최근 8장)

    def load(self):
        if self.enc is None:
            import onnxruntime as ort
            d = RES / "app" / "sam"
            self.enc = ort.InferenceSession(str(d / "sam_encoder.onnx"), providers=["CPUExecutionProvider"])
            self.dec = ort.InferenceSession(str(d / "sam_decoder.onnx"), providers=["CPUExecutionProvider"])

    def embed(self, data):
        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        if max(w, h) > 1024:
            raise ValueError("사진이 1024px 보다 큽니다.")
        x = np.zeros((1, 3, 1024, 1024), np.float32)
        x[0, :, :h, :w] = ((np.asarray(img, np.float32) - self.MEAN) / self.STD).transpose(2, 0, 1)
        t = time.time()
        with self.lock:
            self.load()
            e = self.enc.run(None, {"image": x})[0]
            sid = os.urandom(6).hex()
            self.cache[sid] = e
            while len(self.cache) > 8:
                self.cache.pop(next(iter(self.cache)))
        log(f"사람 지정 준비 {time.time() - t:.2f}초")
        return sid

    def mask(self, req):
        e = self.cache.get(req.get("id"))
        if e is None:
            return None
        c = np.array(req["coords"], np.float32).reshape(1, -1, 2)
        lb = np.array(req["labels"], np.float32).reshape(1, -1)
        with self.lock:
            m = self.dec.run(["low_res_masks"], {"image_embeddings": e, "point_coords": c, "point_labels": lb})[0]
        return np.ascontiguousarray(m.reshape(256, 256), np.float32).tobytes()


SAM = Sam()
TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript", ".mjs": "application/javascript", ".wasm": "application/wasm", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/api/info":
            return self.send(200, json.dumps(ENGINE.state).encode(), "application/json")
        rel = "app/vectorman.html" if p in ("/", "/index.html") else "app" + p
        f = (RES / rel).resolve()
        if RES.resolve() not in f.parents or not f.is_file():
            return self.send(404, b"not found", "text/plain")
        self.send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))

    def do_POST(self):
        p = self.path.split("?")[0]
        if p.startswith("/api/sam/"):
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n <= 0 or n > 50_000_000:
                    raise ValueError("요청 크기가 올바르지 않습니다.")
                body = self.rfile.read(n)
                if p == "/api/sam/embed":
                    return self.send(200, b"{}", "application/json", {"X-Sam-Id": SAM.embed(body)})
                if p == "/api/sam/mask":
                    m = SAM.mask(json.loads(body))
                    if m is None:
                        return self.send(410, json.dumps({"error": "다시 준비 필요"}).encode(), "application/json")
                    return self.send(200, m, "application/octet-stream")
                return self.send(404, b"not found", "text/plain")
            except Exception as e:
                log("사람 지정 실패:", errtext(e))
                return self.send(500, json.dumps({"error": errtext(e)}).encode(), "application/json")
        if p != "/api/infer":
            return self.send(404, b"not found", "text/plain")
        if not ENGINE.state["ready"]:
            return self.send(503, json.dumps({"error": ENGINE.state["error"] or "엔진 준비 중"}).encode(), "application/json")
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0 or n > 200_000_000:
                raise ValueError("사진 크기가 올바르지 않습니다.")
            mask, s = ENGINE.infer(self.rfile.read(n))
            self.send(200, mask, "application/octet-stream", {"X-Mask-Size": str(s), "X-Device": ENGINE.state["device"].encode("utf-8").hex()})
        except Exception as e:
            log("처리 실패:", errtext(e))
            self.send(500, json.dumps({"error": errtext(e)}).encode(), "application/json")


def already_running(port):
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/info", timeout=1) as r:
            return "ready" in json.loads(r.read())
    except Exception:
        return False


def main():
    print(f"Vector Man PC 엔진 v{VERSION}\n이 창을 닫으면 종료됩니다.\n", flush=True)
    if "--no-browser" not in sys.argv and already_running(PORTS[0]):   # 이미 켜져 있으면 화면만 다시 연다
        webbrowser.open(f"http://{HOST}:{PORTS[0]}/")
        return
    srv = None
    for port in PORTS:
        try:
            srv = ThreadingHTTPServer((HOST, port), Handler)
            break
        except OSError:
            continue
    if not srv:
        log("사용할 수 있는 포트가 없습니다 (8765~8785).")
        input("엔터를 누르면 닫힙니다.")
        return
    url = f"http://{HOST}:{port}/"
    threading.Thread(target=ENGINE.load, daemon=True).start()
    log("화면 주소:", url)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
