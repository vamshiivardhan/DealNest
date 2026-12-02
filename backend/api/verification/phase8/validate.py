"""Read-only validation; never imports prices or starts sync fallbacks."""
import asyncio,json,sys
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from api.main import app
from jiomart import sync
OUT=Path(__file__).parent
async def read_api(uid, name):
    messages=[]
    async def receive(): return {'type':'http.request','body':b'', 'more_body':False}
    async def send(message): messages.append(message)
    scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':'GET',
      'scheme':'http','path':'/api/v1/products/compare','raw_path':b'/api/v1/products/compare',
      'query_string':__import__('urllib.parse',fromlist=['urlencode']).urlencode({'platform':'jiomart','limit':2500,'q':name}).encode(),'root_path':'','headers':[],
      'client':('127.0.0.1',123),'server':('test',80)}
    await app(scope,receive,send)
    body=json.loads(b''.join(m.get('body',b'') for m in messages[1:]))
    return messages[0], [r for r in body if any(o['platform_uid'] in uid for o in r['offers'])]
if __name__=='__main__':
    old=json.loads((ROOT/'jiomart/verification/live_evidence.json').read_text())
    db=json.loads((OUT/'database.json').read_text())
    ids={r['platform_uid'] for r in db}
    rows=[]
    for record in db:
        status, found = asyncio.run(read_api({record['platform_uid']}, record['raw_title']))
        rows.extend(found)
    (OUT/'api.json').write_text(json.dumps(rows,indent=2))
    evidence={'checked_at_utc':datetime.utcnow().isoformat(),'http_status':status['status'],
      'cache_control':dict(status['headers']).get(b'cache-control',b'').decode(),
      'original_observations':[r for r in old['samples'] if r['uid'] in ids],
      'current_retailer_api':{'status':'UNAVAILABLE'},
      'websites':{uid:{'price':None,'status':'UNAVAILABLE','reason':'Exact stored URL inaccessible through web tool; browser store and offer conditions unverified'} for uid in ids}}
    # One authorized request only. No retries, proxy, cookie rotation or bypass.
    cookie=sync._load_cookie()
    if cookie:
        import requests,urllib.parse
        cat=sync.load_categories()['jcp'][0]
        filt=f"department:groceries:::l1_category:{cat['l1']}:::l2_category:{cat['l2']}:::journey:quickcommerce:::store_ids:{sync.LOCAL_STORE_ID}"
        try:
            response=requests.get(sync.JCP_PRODUCTS_URL,headers=sync._jcp_headers(cookie),params={'f':filt,'page_id':'*','page_no':1,'page_size':40,'page_type':'number','sort_on':'popular'},timeout=25)
            evidence['current_retailer_api']['http_status']=response.status_code
            if response.status_code==200:
                evidence['current_retailer_api']={'status':'RESPONSE_RECEIVED','observed_at':datetime.utcnow().isoformat(), 'samples':[r for r in response.json().get('items',[]) if str(r.get('uid')) in ids]}
        except requests.RequestException as exc:
            evidence['current_retailer_api']['reason']=type(exc).__name__
    else: evidence['current_retailer_api']['reason']='No authorized cookie available'
    (OUT/'validation.json').write_text(json.dumps(evidence,indent=2,default=str))
    print('API rows:',len(rows),'HTTP:',status['status'],'retailer:',evidence['current_retailer_api'].get('status'),evidence['current_retailer_api'].get('http_status'))
