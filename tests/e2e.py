import re
"""크롬 자동 테스트(가짜 모델). 먼저 tests/setup_vend.sh. 실행: python tests/e2e.py"""
import asyncio, os, json, pathlib, zipfile
from playwright.async_api import async_playwright
T = pathlib.Path(__file__).parent; V = str(T / '.vend') + '/'; OUT = lambda n: str(T / ('.out_' + n))

async def main():
  async with async_playwright() as p:
    b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
    pg = await b.new_page(viewport={'width': 1400, 'height': 860}, accept_downloads=True)
    logs = []; pg.on('console', lambda m: logs.append(m.type + ': ' + m.text)); pg.on('pageerror', lambda e: logs.append('PAGEERR ' + str(e)))
    async def route(r):
      u = r.request.url
      if 'huggingface' in u: return await r.fulfill(path=V + 'fake.onnx', headers={'access-control-allow-origin': '*'})
      if 'jszip' in u: return await r.fulfill(path=V + 'jszip.min.js', content_type='application/javascript')
      if 'onnxruntime-web' in u:
        f = u.split('/')[-1]
        return await r.fulfill(path=V + f, content_type='application/wasm' if f.endswith('.wasm') else 'application/javascript', headers={'access-control-allow-origin': '*'})
      if u.startswith('http'): return await r.abort()
      await r.continue_()
    await pg.route('**/*', route)
    await pg.goto((T.parent / 'web/vectorman.html').as_uri())
    await pg.screenshot(path=OUT('0_empty.png'))
    await pg.set_input_files('#fin', [str(T / 'person.jpg')] * 2)
    await pg.wait_for_function("/\\d/.test(document.getElementById('pts').textContent)", timeout=90000)
    print('1 pts:', await pg.text_content('#pts'), '|', await pg.text_content('#mtext'))
    print('1c 기본 형식:', await pg.evaluate("[...document.querySelectorAll('#fmt .on')].map(b=>b.textContent)"), '|', await pg.text_content('#nmEx'))
    await pg.click('#fmt [data-f=fPsj]'); await pg.click('#fmt [data-f=fAi]'); await pg.click('#fmt [data-f=fSvg]'); await pg.click('#fmt [data-f=fPng]'); await pg.eval_on_selector('#k_suffix', "(e)=>{e.value='_vm';e.dispatchEvent(new Event('input'))}")   # 아래 시험은 예전 기본(SVG·PNG, _vm) 기준
    await pg.screenshot(path=OUT('1_line.png'))
    await pg.eval_on_selector('#k_target', "(e)=>{e.value='40';e.dispatchEvent(new Event('input'))}"); await pg.wait_for_timeout(500)
    print('1b target 40:', await pg.text_content('#pts'))
    await pg.eval_on_selector('#k_target', "(e)=>{e.value='0';e.dispatchEvent(new Event('input'))}"); await pg.wait_for_timeout(300)
    # 설정 변경: 칼선 + 확장 + 모서리
    await pg.click('#rail [data-sec=out]')
    for k, v in [('cut', '30'), ('offset', '10'), ('corner', '50')]:
      await pg.eval_on_selector('#k_' + k, f"(e)=>{{e.value='{v}';e.dispatchEvent(new Event('input'))}}")
    await pg.wait_for_timeout(600)
    print('2 after settings:', await pg.text_content('#pts'), '|', await pg.text_content('#presetBtn'))
    await pg.screenshot(path=OUT('2_cut.png'))
    # 프리셋 저장
    await pg.click('#rail [data-sec=preset]'); await pg.click('#presetSave'); await pg.fill('#pop input', '내 칼선'); await pg.keyboard.press('Enter')
    await pg.wait_for_timeout(200)
    print('3 preset:', await pg.text_content('#presetBtn'), json.loads(await pg.evaluate("localStorage.getItem('vman.presets')"))[0]['name'])
    await pg.click('#presetBtn'); await pg.wait_for_timeout(100); await pg.screenshot(path=OUT('3_presets.png'))
    async with pg.expect_download() as d: await pg.click('#presetPane [data-a=exp]')
    dl = await d.value; await dl.save_as(OUT('presets.json')); print('4 export:', dl.suggested_filename, json.load(open(OUT('presets.json')))['presets'][0]['values']['cut'])
    await pg.click('#plist .pi >> nth=0'); await pg.wait_for_timeout(300)
    print('5 builtin 기본:', await pg.text_content('#presetBtn'), await pg.input_value('#k_cut'))
    await pg.mouse.click(700, 120)
    await pg.set_input_files('#fpreset', OUT('presets.json')); await pg.wait_for_timeout(200)
    print('6 import:', await pg.text_content('#pop .msg')); await pg.click('#pop button')
    await pg.click('#rail [data-sec=preset]'); await pg.click('#plist .pi >> text=내 칼선'); await pg.wait_for_timeout(300)
    print('7 apply user preset cut =', await pg.input_value('#k_cut'))
    await pg.mouse.click(700, 120)
    await pg.click('#runAll'); await pg.wait_for_function("[...document.querySelectorAll('.it small')].every(s=>s.textContent.startsWith('완료'))", timeout=90000)
    await pg.click('#views button[data-v=cut]'); await pg.wait_for_timeout(300); await pg.screenshot(path=OUT('4_cutout.png')); await pg.keyboard.press('2'); await pg.wait_for_timeout(300); await pg.screenshot(path=OUT('6_vmask.png'))
    # 저장: 형식 버튼(기본 SVG·PNG) → [저장] = 파일 2개, 마스크 켜면 3개, [전체 저장] = ZIP
    dls = []; pg.on('download', lambda d: dls.append(d))
    print('fmt on:', await pg.evaluate("[...document.querySelectorAll('#fmt .on')].map(b=>b.textContent)"), '|', await pg.text_content('#nmEx'))
    await pg.click('#sOne'); await pg.wait_for_timeout(1500); print('dl one:', [d.suggested_filename for d in dls]); dls.clear()
    await pg.click('#fmt [data-f=fMask]'); await pg.click('#sOne'); await pg.wait_for_timeout(1500); print('dl one +mask:', [d.suggested_filename for d in dls]); dls.clear()
    async with pg.expect_download() as d: await pg.click('#sAll')
    dl = await d.value; await dl.save_as(OUT('a.zip')); print('dl', dl.suggested_filename, os.path.getsize(OUT('a.zip')), zipfile.ZipFile(OUT('a.zip')).namelist())
    await pg.wait_for_timeout(300); dls.clear()
    # PS 패스: 켜면 JPG(원본 이미지 데이터 + 8BIM 패스 2000·칼선 2001) 저장
    await pg.click('#fmt [data-f=fMask]'); await pg.click('#fmt [data-f=fPng]'); await pg.click('#fmt [data-f=fSvg]'); await pg.click('#fmt [data-f=fPsj]')
    async with pg.expect_download() as d: await pg.click('#sOne')
    dl = await d.value; await dl.save_as(OUT('ps.jpg'))
    from PIL import Image
    im = Image.open(OUT('ps.jpg')); im.load(); ps = im.info.get('photoshop', {})
    src = open(T / 'person.jpg', 'rb').read(); out = open(OUT('ps.jpg'), 'rb').read()
    print('ps jpg:', dl.suggested_filename, im.size, sorted(ps), [ps[k][:12] for k in sorted(ps)][:0], '| 이미지 데이터 그대로:', out[out.index(b'\xff\xda'):] == src[src.index(b'\xff\xda'):])
    await pg.click('#fmt [data-f=fPsj]'); await pg.click('#fmt [data-f=fSvg]'); await pg.click('#fmt [data-f=fPng]'); dls.clear()
    # AI: 켜면 .ai(PDF 호환) 저장 → 페이지 크기 = 사진, 그림 확인
    await pg.click('#fmt [data-f=fSvg]'); await pg.click('#fmt [data-f=fPng]'); await pg.click('#fmt [data-f=fAi]')
    async with pg.expect_download() as d: await pg.click('#sOne')
    dl = await d.value; await dl.save_as(OUT('a.ai')); ai = open(OUT('a.ai'), 'rb').read()
    print('ai:', dl.suggested_filename, len(ai), ai[:8], re.search(rb'/MediaBox \[[^\]]*\]', ai).group().decode(), '| 사진', Image.open(T / 'person.jpg').size)
    await pg.click('#fmt [data-f=fAi]'); await pg.click('#fmt [data-f=fSvg]'); await pg.click('#fmt [data-f=fPng]'); dls.clear()
    # 되돌리기: 슬라이더 3번 변경 → Ctrl+Z 3번 → 처음 값, Ctrl+Shift+Z → 다시
    v0 = await pg.input_value('#k_thr')
    for v in ['0.3', '0.4', '0.6']:
      await pg.eval_on_selector('#k_thr', f"(e)=>{{e.value='{v}';e.dispatchEvent(new Event('input'))}}"); await pg.wait_for_timeout(500)
    await pg.mouse.click(700, 120)
    for _ in range(3): await pg.keyboard.press('Control+z'); await pg.wait_for_timeout(100)
    u = await pg.input_value('#k_thr'); await pg.keyboard.press('Control+Shift+z'); await pg.wait_for_timeout(100)
    print('9 undo:', v0, '→', u, '| redo →', await pg.input_value('#k_thr'), '| 페더 라벨:', await pg.text_content('label[for=k_feather]'), '| 확장 범위:', await pg.get_attribute('#k_offset', 'max'))
    await pg.click('#rail [data-sec=preset]'); print('10 presets:', [await e.text_content() for e in await pg.query_selector_all('#plist .pi span')]); await pg.mouse.click(700, 120)
    # 누적형 브러시: [+] 두 번 칠함 → 점 증가(누적), [−] 칠함 → 감소, 전체 지우기 → Ctrl+Z 복구
    box = await pg.query_selector('#cv'); bb = await box.bounding_box()
    async def stroke(alt=False):
      if alt: await pg.keyboard.down('Alt')
      await pg.mouse.move(bb['x'] + bb['width'] * .35, bb['y'] + 120); await pg.mouse.down()
      for k in range(12): await pg.mouse.move(bb['x'] + bb['width'] * (.35 + k * .025), bb['y'] + 140 + k * 8)
      await pg.mouse.up()
      if alt: await pg.keyboard.up('Alt')
      await pg.wait_for_timeout(600); return (await pg.text_content('#pts')).split('점')[0]
    p0 = (await pg.text_content('#pts')).split('점')[0]
    await pg.click('#tools [data-m="+"]'); a1 = await stroke(); a2 = await stroke()
    await pg.mouse.move(bb['x'] + bb['width'] * .4, bb['y'] + 150); await pg.wait_for_timeout(100); hv = await pg.text_content('#hv')
    await pg.screenshot(path=OUT('5_brush.png'))
    await pg.keyboard.press('2'); await pg.wait_for_timeout(300); await pg.mouse.move(bb['x'] + bb['width'] * .45, bb['y'] + 160); await pg.wait_for_timeout(200); await pg.screenshot(path=OUT('7_vmask_brush.png')); await pg.keyboard.press('1')
    a3 = await stroke(alt=True)
    await pg.click('#tools [data-m="-"]'); a4 = await stroke(); a5 = await stroke()
    await pg.click('#zclear'); await pg.wait_for_timeout(500); a6 = (await pg.text_content('#pts')).split('점')[0] + ' 표시칸 ' + str(await pg.evaluate("document.querySelector('#cv') && 0"))
    await pg.click('#tools [data-t="view"]'); await pg.mouse.click(700, 120)
    await pg.keyboard.press('Control+z'); await pg.wait_for_timeout(500); a7 = (await pg.text_content('#pts')).split('점')[0]
    print('11 brush:', p0, '| +', a1, '| + 누적', a2, '| 칸', hv, '| Alt', a3, '| −', a4, '| − 누적', a5, '| 전체 지우기', a6, '| Ctrl+Z', a7)
    await pg.keyboard.press('Control+Shift+z'); await pg.wait_for_timeout(300)
    async with pg.expect_download() as d: await pg.click('#sOne')
    dl = await d.value; print('12 svg name:', dl.suggested_filename)
    # 목록 삭제: Del → 1개, Ctrl+Z → 2개, 오른쪽 메뉴 삭제
    await pg.click('.it >> nth=1'); await pg.wait_for_timeout(400); await pg.mouse.click(700, 300)
    await pg.keyboard.press('Delete'); await pg.wait_for_timeout(300); n1 = await pg.locator('.it').count()
    await pg.keyboard.press('Control+z'); await pg.wait_for_timeout(500); n2 = await pg.locator('.it').count()
    await pg.click('.it >> nth=0', button='right'); await pg.click('#ctx [data-a=del]'); await pg.wait_for_timeout(300); n3 = await pg.locator('.it').count()
    await pg.keyboard.press('Control+z'); await pg.wait_for_timeout(500)
    print('13 list:', n1, '→ undo', n2, '→ 오른쪽 삭제', n3, '→ undo', await pg.locator('.it').count(), '| 선택', await pg.text_content('.it.sel b'))
    # v0.8: 파일명 뒤 단어 · 배경색 · 설정 아이콘 → 스크롤 강조
    await pg.eval_on_selector('#k_suffix', "(e)=>{e.value='_te/st';e.dispatchEvent(new Event('input'))}"); await pg.wait_for_timeout(200)
    async with pg.expect_download() as d: await pg.click('#sOne')
    print('14 name:', (await d.value).suggested_filename, '|', await pg.text_content('#nmEx'))
    await pg.wait_for_timeout(1200)
    # 17 v0.9: 파일명 규칙 · 하위 폴더 · 폴더에 바로 · 처리 후 바로 저장 · 프리셋과 분리
    setv = lambda k, v: pg.eval_on_selector('#k_' + k, f"(e)=>{{e.value='{v}';e.dispatchEvent(new Event('input'))}}")
    await setv('prefix', 'P_'); await setv('seq', '3'); await pg.eval_on_selector('#k_subdir', "(e)=>{e.checked=true;e.dispatchEvent(new Event('input'))}")
    print('17a ex:', await pg.text_content('#nmEx'), '| preset:', await pg.text_content('#presetBtn'))
    async with pg.expect_download() as d: await pg.click('#sAll')
    dl = await d.value; await dl.save_as(OUT('b.zip')); print('17b zip:', sorted(zipfile.ZipFile(OUT('b.zip')).namelist()))
    await pg.evaluate('''window.__w=[];const mk=(pre)=>({name:pre||'출력',async getDirectoryHandle(n){return mk((pre?pre+'/':'')+n)},async getFileHandle(n){const p=(pre?pre+'/':'')+n;return {async createWritable(){return {async write(b){window.__w.push([p,b.size])},async close(){}}}}},async queryPermission(){return 'granted'},async requestPermission(){return 'granted'}});
      window.showDirectoryPicker=async()=>{const h=mk('');h.name='출력';return h}''')
    await setv('saveTo', 'dir'); await pg.click('#sAll'); await pg.wait_for_timeout(2500)
    print('17c dir:', await pg.evaluate('window.__w.map(x=>x[0]+":"+(x[1]>0))'), '|', await pg.text_content('#nmEx'))
    # v0.9.2 저장할 때마다 폴더 고르기: 저장 2번 = 폴더 창 2번
    await pg.evaluate("window.__pk=0;const o=window.showDirectoryPicker;window.showDirectoryPicker=async(x)=>{window.__pk++;return o(x)}")
    await setv('saveTo', 'ask'); await pg.click('#sOne'); await pg.wait_for_timeout(1500); await pg.click('#sOne'); await pg.wait_for_timeout(1500)
    print('17f ask: 폴더 창', await pg.evaluate('window.__pk'), '번 |', await pg.text_content('#nmEx'))
    # v0.9.2 폴더째 드래그(가짜 항목): 하위 폴더까지 사진만 이름순, txt 건너뜀
    n0 = await pg.evaluate("document.querySelectorAll('.it').length")
    await pg.evaluate('''(async()=>{const b=await (await fetch(document.querySelector('.it img')?.src||'data:,')).blob().catch(()=>new Blob());
      const F=(n,t)=>({isFile:true,isDirectory:false,name:n,file:(ok)=>ok(new File([b],n,{type:t}))});
      const D=(n,kids)=>({isFile:false,isDirectory:true,name:n,createReader:()=>{let d=false;return {readEntries:(ok)=>{ok(d?[]:kids);d=true}}}});
      const root=D('사진',[F('b10.jpg','image/jpeg'),F('b2.jpg','image/jpeg'),F('메모.txt','text/plain'),D('하위',[F('a1.png','image/png')])]);
      document.dispatchEvent(Object.assign(new Event('drop'),{dataTransfer:{files:[],items:[{webkitGetAsEntry:()=>root}]}}))})()''')
    await pg.wait_for_timeout(800)
    print('17g folder drop:', await pg.evaluate("[...document.querySelectorAll('.it b, .it .nm, .it span')].map(e=>e.textContent).slice(-6)"), '| 추가', await pg.evaluate("document.querySelectorAll('.it').length") - n0, '|', await pg.text_content('#busy'))
    await setv('saveTo', 'zip'); await pg.eval_on_selector('#k_autoSave', "(e)=>{e.checked=true;e.dispatchEvent(new Event('input'))}")
    await pg.set_input_files('#fin', [str(T / 'person.jpg')]); await pg.wait_for_timeout(300)
    async with pg.expect_download(timeout=90000) as d: await pg.click('#runAll')
    dl = await d.value; await dl.save_as(OUT('c.zip')); print('17d auto:', dl.suggested_filename, len(zipfile.ZipFile(OUT('c.zip')).namelist()), '개')
    await pg.click('#rail [data-sec=preset]'); await pg.click('#plist .pi >> text=칼선용'); await pg.wait_for_timeout(300)
    print('17e 프리셋 바꿔도 유지:', await pg.input_value('#k_prefix'), await pg.input_value('#k_seq'), await pg.evaluate("[...document.querySelectorAll('#fmt .on')].map(b=>b.textContent)"), '|', await pg.text_content('#presetBtn'))
    await pg.mouse.click(700, 120)
    await pg.click('#views [data-v=vmask]'); await pg.click('#bgBox [data-bg="#00b140"]'); await pg.click('#rail [data-sec=brush]'); await pg.wait_for_timeout(900)
    await pg.screenshot(path=OUT('9_bg.png'))
    await pg.click('#views [data-v=line]'); await pg.wait_for_timeout(300)
    pxl = await pg.evaluate("(()=>{const c=document.getElementById('cv'),g=c.getContext('2d');return [...g.getImageData(Math.round(c.width*0.5),Math.round(c.height*0.06),1,1).data].slice(0,3)})()")
    print('15b 벡터 보기 바깥 픽셀', pxl); await pg.screenshot(path=OUT('9b_bg_line.png'))
    px = await pg.evaluate("(()=>{const c=document.getElementById('cv'),g=c.getContext('2d'),v=window.devicePixelRatio||1,r=document.getElementById('cv').getBoundingClientRect();return [...g.getImageData(Math.round(c.width*0.5),Math.round(c.height*0.06),1,1).data].slice(0,3)})()")
    opn = await pg.evaluate("[...document.querySelectorAll('#drawer .sec.open')].map(x=>x.dataset.sec)")
    await pg.click('#allBtn'); opn2 = await pg.evaluate("document.querySelectorAll('#drawer .sec.open').length")
    print('15 bg: 사진 위쪽 픽셀', px, '| 작업대', await pg.evaluate("getComputedStyle(document.getElementById('stage')).backgroundColor"), '| 펼침', opn, '→ 전체 펴기', opn2, '| hl:', await pg.evaluate("document.querySelector('#drawer .sec.hl').dataset.sec"), '| top:', await pg.text_content('#topline'))
    await pg.screenshot(path=OUT('8_layout.png'))
    # 16 확대·축소
    bx = await pg.evaluate("(()=>{const r=document.getElementById('cv').getBoundingClientRect();return [r.left+r.width*0.3,r.top+r.height*0.3]})()")
    await pg.mouse.move(*bx); vw0 = await pg.evaluate("[__vw.ox,__vw.oy,__vw.s]")
    ip0 = await pg.evaluate(f"[({bx[0]}-document.getElementById('cv').getBoundingClientRect().left-__vw.ox)/__vw.s]")
    await pg.mouse.wheel(0, -600); await pg.wait_for_timeout(200)
    z1 = await pg.text_content('#zlab'); ip1 = await pg.evaluate(f"[({bx[0]}-document.getElementById('cv').getBoundingClientRect().left-__vw.ox)/__vw.s]")
    await pg.click('#zoom [data-z="+"]'); z2 = await pg.text_content('#zlab')
    await pg.screenshot(path=OUT('10_zoom.png'))
    x0 = await pg.evaluate('__vw.ox'); await pg.mouse.move(*bx); await pg.mouse.down(button='middle'); await pg.mouse.move(bx[0]+80, bx[1]); await pg.mouse.up(button='middle')
    x1 = await pg.evaluate('__vw.ox')
    await pg.keyboard.down(' '); await pg.mouse.down(); await pg.mouse.move(bx[0]+40, bx[1]); await pg.mouse.up(); await pg.keyboard.up(' ')
    x2 = await pg.evaluate('__vw.ox')
    await pg.keyboard.press('0'); z3 = await pg.text_content('#zlab'); vw3 = await pg.evaluate("[__vw.ox,__vw.oy,__vw.s]")
    print('16 zoom: 휠', z1, '커서 아래 고정', round(ip0[0],1), '→', round(ip1[0],1), '| + →', z2, '| 가운데 드래그 Δ', round(x1-x0), '| 스페이스 드래그 Δ', round(x2-x1), '| 0 →', z3, '맞춤 복귀', [round(a-b,2) for a,b in zip(vw3,vw0)])
    # 18 v0.9.6 인식 실패 표시: 파랑 사진(가짜 모델 = 빈 마스크) → 목록 빨강 '인식 실패' + 전체 처리 후 'N장 인식 실패'
    from PIL import Image as _I
    _I.new('RGB', (320, 240), (20, 40, 220)).save(OUT('blue.jpg'))
    await pg.eval_on_selector('#k_autoSave', "(e)=>{e.checked=false;e.dispatchEvent(new Event('input'))}")
    await pg.set_input_files('#fin', [OUT('blue.jpg')]); await pg.wait_for_timeout(300)
    await pg.evaluate("window.__bz=[];new MutationObserver(()=>window.__bz.push(document.getElementById('busy').textContent)).observe(document.getElementById('busy'),{childList:true,characterData:true,subtree:true})")
    await pg.click('#runAll')
    await pg.wait_for_function("[...document.querySelectorAll('.it')].some(e=>e.querySelector('b').textContent.startsWith('.out_blue'))&&[...document.querySelectorAll('.it small')].every(s=>!s.textContent.startsWith('처리'))", timeout=90000)
    await pg.wait_for_timeout(300)
    fl = await pg.evaluate("[...document.querySelectorAll('.it')].map(e=>[e.querySelector('b').textContent,e.classList.contains('fail'),e.querySelector('small').textContent,getComputedStyle(e.querySelector('small')).color,getComputedStyle(e).boxShadow])")
    bad = [x for x in fl if x[1]]; good = [x for x in fl if x[0] == 'person.jpg']
    print('18 fail:', bad, '| person 정상:', all(not x[1] for x in good), '| flash:', [t for t in await pg.evaluate('window.__bz') if '인식 실패' in t])
    await pg.click('.it.fail'); await pg.wait_for_timeout(600)
    print('18b 선택:', await pg.text_content('#pts'), '| 패스', await pg.text_content('#stPaths'), '|', await pg.evaluate("document.querySelector('.it.sel').className"), await pg.text_content('.it.sel small'))
    await pg.screenshot(path=OUT('11_fail.png'))
    # 새로고침 후 마지막 설정 기억
    await pg.reload(); await pg.wait_for_timeout(500)
    print('8 reload:', await pg.text_content('#presetBtn'), await pg.input_value('#k_cut'))
    errs = [l for l in logs if 'PAGEERR' in l or l.startswith('error')]
    print('errors:', errs[:5])
    await b.close()
asyncio.run(main())
