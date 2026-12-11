// 엔진 단위 테스트: node tests/test_core.js
const C = require('../src/core.js'), fs = require('fs'), assert = require('assert');
const w = 200, h = 200, p = new Float32Array(w * h);
for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
  const r = Math.hypot(x - 100, y - 100);
  if (r < 70 && r >= 25) p[y * w + x] = 1;                    // 도넛
  if (r < 5) p[y * w + x] = 1;                                // 구멍 안 작은 섬
  if (x >= 185 && y >= 185 && x < 195 && y < 195) p[y * w + x] = 1; // 작은 덩어리
}
const base = { threshold: .5, smooth: 1, simplify: 1, curve: true, corner: 0, speck: 0, hole: 0, people: 0, offset: 0, cut: 0, scale: 1 };
const run = o => C.vectorize(p, w, h, { ...base, ...o });
const area = r => r.bin.reduce((a, b) => a + b, 0);
let r = run({}); assert.strictEqual(r.paths, 4, '도넛 2 + 섬 + 덩어리');
r = run({ speck: 0.02 }); assert.strictEqual(r.paths, 2, '작은 조각 제거');
r = run({ people: 1 }); assert.strictEqual(r.paths, 2, '가장 큰 1개');
r = run({ speck: 0.02, hole: Infinity }); assert.strictEqual(r.paths, 1, '구멍 전부 메움');
const a0 = area(run({ people: 1 })), a1 = area(run({ people: 1, offset: 5 })), a2 = area(run({ people: 1, offset: -5 }));
assert(a1 > a0 && a2 < a0, '확장·축소');
r = run({ people: 1, cut: 8 }); assert(r.cut.startsWith('M') && (r.cut.match(/M/g) || []).length === 1, '칼선 = 바깥 1개');
const sq = new Float32Array(w * h); for (let y = 50; y < 150; y++) for (let x = 50; x < 150; x++) sq[y * w + x] = 1;
const soft = C.vectorize(sq, w, h, { ...base, simplify: 2 }), hard = C.vectorize(sq, w, h, { ...base, simplify: 2, corner: 50 });
assert(hard.d !== soft.d, '모서리 보존 적용');
// 성능
const W = 2048, H = 1536, q = new Float32Array(W * H);
for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) q[y * W + x] = Math.hypot((x - 1024) / 700, (y - 800) / 600) < 1 + 0.05 * Math.sin(x / 7) ? 1 : 0;
let t = Date.now(); C.vectorize(q, W, H, { ...base, smooth: 3, speck: .02, hole: .003, offset: 10, cut: 20 });
console.log('ok · 2048x1536 확장+칼선', Date.now() - t, 'ms');
fs.writeFileSync(__dirname + '/out_core.svg', `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}"><path d="${hard.d}"/><path fill="none" stroke="red" d="${r.cut}"/><path fill-rule="evenodd" fill="#555" d="${r.d}"/></svg>`);
// 포토샵 패스: 레코드 구조 · JPEG 에 넣기(이미지 데이터 그대로) · 기존 패스 바꿔 쓰기
{
  const r2 = run({ people: 1 }), d = C.psPathData(r2.d, w, h), dv = new DataView(d.buffer, d.byteOffset);
  assert(d.length % 26 === 0 && dv.getUint16(0) === 6 && dv.getUint16(26) === 8, '첫 레코드 = 채우기 규칙');
  const subs = C.parseD(r2.d); assert.strictEqual(dv.getUint16(52), 0); assert.strictEqual(dv.getUint16(54), subs[0].segs.length, '하위 패스 점 수');
  assert.strictEqual(d.length / 26, 2 + subs.reduce((a, s) => a + 1 + s.segs.length, 0), '레코드 수');
  const ax = dv.getInt32(52 + 26 + 2 + 12) / 16777216 * w, a0 = subs[0].segs[0].l || subs[0].segs[0].c[2];
  assert(Math.abs(ax - a0[0]) < 1e-3, '좌표 = 사진 대비 8.24');
  const jpg = fs.readFileSync(__dirname + '/person.jpg'), blk = [C.psIRB(2000, 'Vector Man', d), C.psIRB(2999, '', C.psPascal('Vector Man'))];
  const out = C.jpegWithPaths(new Uint8Array(jpg), blk), again = C.jpegWithPaths(out, [C.psIRB(2000, 'Vector Man', d)]);
  const sos = b => Buffer.from(b).indexOf(Buffer.from([0xFF, 0xDA]));
  assert(Buffer.from(out).subarray(sos(out)).equals(jpg.subarray(sos(jpg))), '이미지 데이터 그대로');
  assert.strictEqual(again.length, out.length - blk[1].length, '다시 넣으면 기존 패스 교체');
  fs.writeFileSync(__dirname + '/out_path.jpg', out);
  console.log('ok · PS 패스', d.length / 26, '레코드 · jpg', jpg.length, '→', out.length, '· 방향', C.jpegOrientation(out));
}
// AI(.ai = PDF 호환): xref 위치 · 경로 연산 · 좌표 뒤집기
{
  const r3 = run({ people: 1, cut: 8 }), b = C.aiFile([{ d: r3.d, fill: '#000000' }, { d: r3.cut, stroke: '#ff0000', sw: 1 }], w, h), s = Buffer.from(b).toString('latin1');
  assert(s.startsWith('%PDF-1.4') && s.trimEnd().endsWith('%%EOF'), 'PDF 머리·꼬리');
  const x = +s.match(/startxref\n(\d+)/)[1]; assert(s.startsWith('xref', x), 'startxref 위치');
  const offs = s.slice(x).match(/(\d{10}) 00000 n/g).map(t => +t.slice(0, 10));
  offs.forEach((o, i) => assert(s.startsWith(`${i + 1} 0 obj`, o), 'xref 오프셋 ' + (i + 1)));
  const len = +s.match(/\/Length (\d+)/)[1], st = s.indexOf('stream\n') + 7; assert.strictEqual(s.slice(st + len, st + len + 9), 'endstream', '스트림 길이');
  assert(/\nf\*\n/.test(s) && /\nS\n/.test(s) && s.includes(`1 0 0 -1 0 ${h} cm`), '채움(even-odd)·선·좌표 뒤집기');
  assert.strictEqual((s.match(/ m\n/g) || []).length, C.parseD(r3.d).length + C.parseD(r3.cut).length, '하위 패스 수');
  const big = Buffer.from(C.aiFile([{ d: 'M0 0L100 0L100 100Z', fill: '#fff' }], 28800, 1000)).toString('latin1');
  assert(big.includes('/MediaBox [0 0 14400 500]') && big.includes('0.5 0 0 -0.5 0 500 cm'), '14400pt 넘으면 줄임');
  fs.writeFileSync(__dirname + '/out_core.ai', b);
  console.log('ok · AI', b.length, 'bytes');
}
// 확장·축소 = 벡터 전용: mbin(비트맵용)은 offset 과 무관 (v0.9.5)
{
  const a0 = run({ people: 1 }), a5 = run({ people: 1, offset: 5 }), an = run({ people: 1, offset: -5 });
  const sum = x => x.reduce((s, v) => s + v, 0);
  assert(sum(a5.bin) > sum(a0.bin) && sum(an.bin) < sum(a0.bin), '벡터용 bin 은 확장·축소 반영');
  assert(sum(a5.mbin) === sum(a0.mbin) && sum(an.mbin) === sum(a0.mbin), '비트맵용 mbin 은 확장·축소 무관');
  console.log('ok · 확장·축소 = 벡터 전용');
}
