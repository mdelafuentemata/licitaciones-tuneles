import requests, time, re, os
from collections import Counter
from xml.etree import ElementTree as ET
UA={"User-Agent":"tunnel-tenders-bot/1.0 (+https://github.com/mdelafuentemata/licitaciones-tuneles)"}
def get(u,method="GET"):
    for i in range(5):
        try:
            r=requests.request(method,u,headers=UA,timeout=(30,120),allow_redirects=True); r.raise_for_status(); return r
        except Exception as e:
            print(f"   retry {i+1}: {type(e).__name__}"); time.sleep(10*(i+1))
    raise SystemExit("fallo definitivo "+u)
FEEDS={"perfiles":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
       "agregadas":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores.atom"}
A="{http://www.w3.org/2005/Atom}"
os.makedirs("out",exist_ok=True)
for name,url in FEEDS.items():
    print(f"\n===== {name} =====")
    nxt=url; found=0
    for page in range(8):
        t0=time.time(); r=get(nxt)
        print(f"page {page}: {len(r.content)/1e6:.2f} MB {time.time()-t0:.1f}s")
        if page==0: open(f"out/{name}_p0.atom","wb").write(r.content)
        root=ET.fromstring(r.content); entries=root.findall(A+"entry")
        ups=sorted(e.findtext(A+"updated") for e in entries)
        print(f"   entries={len(entries)} updated {ups[0] if ups else None} .. {ups[-1] if ups else None}")
        st=re.findall(r"ContractFolderStatusCode[^>]*>(\w+)<",r.text)
        print("   status:",dict(Counter(st)))
        for e in entries:
            raw=ET.tostring(e,encoding="unicode")
            if re.search(r">4522[12]\d{3}<",raw) or re.search(r"t[uú]nel",raw,re.I):
                found+=1
                if found<=4: open(f"out/{name}_tunel_{found}.xml","w").write(raw)
        links=[l for l in root.findall(A+"link") if l.get("rel")=="next"]
        if not links: break
        nxt=links[0].get("href")
        if page==0: print("   next:",nxt)
    print("tunel-like entries:",found)
for name,base in [("perfiles","https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_{}.zip"),("agregadas","https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores_{}.zip")]:
    for ym in ["202611","202612"]:
        r=get(base.format(ym),"HEAD"); print(f"ZIP {name} {ym}: {int(r.headers.get('Content-Length',0))/1e6:.1f} MB")
