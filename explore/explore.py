import requests, time, re, sys, os
from xml.etree import ElementTree as ET
UA={"User-Agent":"tunnel-tenders-bot/1.0 (+https://github.com/mdelafuentemata/licitaciones-tuneles)"}
FEEDS={
 "perfiles":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
 "agregadas":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores.atom",
}
A="{http://www.w3.org/2005/Atom}"
os.makedirs("out",exist_ok=True)
for name,url in FEEDS.items():
    print(f"\n===== {name} =====")
    nxt=url; found=0
    for page in range(6):
        t0=time.time()
        r=requests.get(nxt,headers=UA,timeout=60)
        dt=time.time()-t0
        print(f"page {page}: HTTP {r.status_code} {len(r.content)/1e6:.2f} MB {dt:.1f}s url={nxt}")
        if page==0: open(f"out/{name}_p0.atom","wb").write(r.content)
        root=ET.fromstring(r.content)
        entries=root.findall(A+"entry")
        ups=[e.findtext(A+"updated") for e in entries]
        print(f"   entries={len(entries)} updated {min(ups) if ups else None} .. {max(ups) if ups else None}")
        txt=r.text
        cpvs=re.findall(r"ItemClassificationCode[^>]*>(\d{8})<",txt)
        st=re.findall(r"ContractFolderStatusCode[^>]*>(\w+)<",txt)
        from collections import Counter
        print("   status:",dict(Counter(st)))
        print("   cpv 45221*:",sum(1 for c in cpvs if c.startswith("45221")))
        for e in entries:
            raw=ET.tostring(e,encoding="unicode")
            if re.search(r">45221\d{3}<",raw) or re.search(r"t[uú]nel",raw,re.I):
                found+=1
                if found<=3: open(f"out/{name}_tunel_{found}.xml","w").write(raw)
        links=[l for l in root.findall(A+"link") if l.get("rel")=="next"]
        if not links: print("   no next"); break
        nxt=links[0].get("href")
    print("tunel-like entries found in pages:",found)
for name,base in [("perfiles","https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_{}.zip"),("agregadas","https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores_{}.zip")]:
    for ym in ["202611","202612"]:
        try:
            r=requests.head(base.format(ym),headers=UA,timeout=60,allow_redirects=True)
            print(f"ZIP {name} {ym}: HTTP {r.status_code} size={int(r.headers.get('Content-Length',0))/1e6:.1f} MB")
        except Exception as ex: print("ZIP err",name,ym,ex)
