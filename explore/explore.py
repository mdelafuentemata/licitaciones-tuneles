import requests, time, re
from xml.etree import ElementTree as ET
UA={"User-Agent":"tunnel-tenders-bot/1.0 (+https://github.com/mdelafuentemata/licitaciones-tuneles)"}
def get(u):
    for i in range(5):
        try:
            r=requests.get(u,headers=UA,timeout=(30,120)); r.raise_for_status(); return r
        except Exception as e: print("retry",i,type(e).__name__); time.sleep(10*(i+1))
A="{http://www.w3.org/2005/Atom}"
for name,url in {"perfiles":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
                 "agregadas":"https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores.atom"}.items():
    nxt=url; shown=0
    for page in range(4):
        r=get(nxt); root=ET.fromstring(r.content)
        for e in root.findall(A+"entry"):
            raw=ET.tostring(e,encoding="unicode")
            if re.search(r">4522[12]\d{3}<",raw) and "PUB<" in raw and shown<1:
                shown+=1
                s=re.sub(r'\s+xmlns:\w+="[^"]+"','',raw)
                print(f"\n######## SAMPLE {name} ########"); print(s[:9000]); print("######## END ########")
        if shown: break
        l=[x for x in root.findall(A+"link") if x.get("rel")=="next"]
        if not l: break
        nxt=l[0].get("href")
