import requests, time, json
UA={"User-Agent":"tunnel-tenders-bot/1.0 (+https://github.com/mdelafuentemata/licitaciones-tuneles)"}
print("== Conectividad ==")
for u in ["https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
          "https://contrataciondelestado.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
          "http://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
          "https://www.hacienda.gob.es/","https://datos.gob.es/","https://www.boe.es/","https://api.ted.europa.eu/"]:
    t0=time.time()
    try:
        r=requests.get(u,headers=UA,timeout=(20,40),stream=True); n=len(next(r.iter_content(200000),b""))
        print(f"OK  {r.status_code} {time.time()-t0:.1f}s {u}")
    except Exception as e: print(f"ERR {type(e).__name__} {time.time()-t0:.1f}s {u}")
print("\n== TED API v3 ==")
CPV="45221000 45221100 45221200 45221240 45221241 45221242 45221243 45221244 45221245 45221246 45221247 45221248 45221250 45221251 45221252 45262650"
FIELDS=["publication-number","notice-title","buyer-name","publication-date","notice-type","classification-cpv","deadline-receipt-tender-date-lot","place-of-performance","links","estimated-value-lot","buyer-country"]
for q in [f"classification-cpv IN ({CPV}) AND buyer-country=ESP AND publication-date>=20261001",
          f"classification-cpv IN ({CPV}) AND place-of-performance IN (ESP) AND publication-date>=20261001",
          f"classification-cpv IN ({CPV}) AND publication-date>=20261001"]:
    for fields in [FIELDS, ["publication-number","notice-title","publication-date"]]:
        r=requests.post("https://api.ted.europa.eu/v3/notices/search",json={"query":q,"fields":fields,"limit":5,"page":1,"scope":"ALL"},timeout=60)
        print(f"\nQ: {q[-60:]} | fields={len(fields)} -> HTTP {r.status_code}")
        print(r.text[:1500])
        if r.status_code==200: break
