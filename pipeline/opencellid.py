"""Bounded, licensed OpenCellID area collection. API key stays on this computer/server."""
import argparse,csv,gzip,hashlib,json,math,os,sqlite3,threading,time,urllib.error,urllib.parse,urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path
from contextlib import closing

BASE='https://opencellid.org/cell/getInArea'
BUDGET_LOCK=threading.Lock()
HEADER=['radio','mcc','net','area','cell','unit','lon','lat','range','samples','changeable','created','updated','averageSignal']

class CollectionError(Exception):pass

class ProviderError(CollectionError):
    """Only fixed, safe diagnostics: provider messages can contain credentials."""
    def __init__(self,kind,status=0,retry_after=0,code=0,reason='service_error'):
        self.kind=kind;self.status=status;self.retry_after=retry_after;self.code=code;self.reason=reason
        super().__init__('OpenCellID '+kind+' response (HTTP '+str(status)+').')

def retry_seconds(headers,now):
    value=(headers or {}).get('Retry-After','')
    try:
        seconds=float(value)
        return max(0,seconds) if math.isfinite(seconds) else 0
    except (ValueError,TypeError):
        try:return max(0,parsedate_to_datetime(value).timestamp()-now)
        except (ValueError,TypeError,OverflowError):return 0

class SameProvider(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,url):
        target=urllib.parse.urlsplit(url)
        if target.scheme!='https' or target.hostname!='opencellid.org' or target.username or target.password:
            raise CollectionError('The provider redirected outside its HTTPS service.')
        return super().redirect_request(req,fp,code,msg,headers,url)

def local_key(folder=Path('.')):
    key=os.environ.get('OPENCELLID_API_KEY','').strip()
    if not key and (folder/'.env').exists():
        for line in (folder/'.env').read_text(encoding='utf-8-sig').splitlines():
            if line.strip().startswith('OPENCELLID_API_KEY='):
                key=line.split('=',1)[1].strip().strip(chr(34)).strip(chr(39));break
    if not key or key.lower() in ('your_token','your_api_key'):
        raise CollectionError('Enter OPENCELLID_API_KEY in the ignored local .env file or server environment.')
    return key

def bounds(value):
    try:a,b,c,d=map(float,value.split(','))
    except (ValueError,TypeError):raise CollectionError('Use latmin,lonmin,latmax,lonmax.') from None
    if not all(math.isfinite(x) for x in (a,b,c,d)) or not(6<=a<c<=38 and 67<=b<d<=99):
        raise CollectionError('Choose a valid small bounding box in India.')
    area=(c-a)*(d-b)*(math.pi/180*6371000)**2*math.cos(math.radians((a+c)/2))
    if area>3900000:raise CollectionError('Each search box must be smaller than 3.9 square kilometres.')
    return ','.join(format(x,'.9f') for x in (a,b,c,d))

def _reserve_request(folder,key,now):
    path=folder/'opencellid-budget.json';identity=hashlib.sha256(key.encode()).hexdigest()
    try:state=json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:state={}
    except (ValueError,OSError):raise CollectionError('The local API budget file could not be read; do not reset it to bypass limits.') from None
    state={owner:[x for x in calls if now-x<86400] for owner,calls in state.items()}
    if sum(len(calls) for calls in state.values())>=1000:raise CollectionError('The local rolling 24-hour allowance is exhausted. Try later; do not rotate keys.')
    calls=state.get(identity,[]);calls.append(now);state[identity]=calls
    pending=path.with_suffix('.pending');pending.write_text(json.dumps(state),encoding='utf-8');pending.replace(path)

def reserve_request(folder,key,now):
    with BUDGET_LOCK:_reserve_request(folder,key,now)

def request_page(key,bbox,offset,folder,opener=None,now=None,radio=None):
    reserve_request(folder,key,time.time() if now is None else now)
    return fetch_page(key,bbox,offset,opener,now,radio)

def fetch_page(key,bbox,offset,opener=None,now=None,radio=None):
    """Transport only. The hosted worker durably reserves credits before using it."""
    now=time.time() if now is None else now
    parameters={'key':key,'BBOX':bbox,'limit':50,'offset':offset,'format':'json'}
    if radio:parameters['radio']=radio
    query=urllib.parse.urlencode(parameters)
    request=urllib.request.Request(BASE+'?'+query,headers={'User-Agent':'RailChart-Tower-Collector/0.1','Accept':'application/json'})
    try:
        with (opener or urllib.request.build_opener(SameProvider())).open(request,timeout=25) as response:
            body=response.read(2000001)
            if len(body)>2000000:raise ProviderError('invalid',200,reason='oversize_response')
        data=json.loads(body)
    except urllib.error.HTTPError as error:
        try:
            failure=json.loads(error.read(65537));code=int(failure.get('code',0)) if isinstance(failure,dict) else 0
        except (OSError,ValueError,TypeError,AttributeError):code=0
        kind={7:'quota',2:'auth',3:'invalid',4:'access',5:'temporary',1:'temporary'}.get(code)
        kind=kind or ('quota' if error.code==429 else 'auth' if error.code==401 else 'access' if error.code==403 else 'invalid' if error.code in (400,404,422) else 'temporary')
        raise ProviderError(kind,error.code,retry_seconds(error.headers,now),code,'http_error') from None
    except urllib.error.URLError as error:
        raise ProviderError('temporary',reason='network_timeout' if isinstance(error.reason,TimeoutError) else 'network_error') from None
    except TimeoutError:
        raise ProviderError('temporary',reason='network_timeout') from None
    except OSError:
        raise ProviderError('temporary',reason='network_error') from None
    except ValueError:
        raise ProviderError('temporary',reason='unreadable_response') from None
    if not isinstance(data,dict) or not isinstance(data.get('cells'),list) or data.get('error') or str(data.get('code','0')) not in ('0',''):
        # Error responses may echo the API key. Never print/store their messages.
        code=str(data.get('code','')) if isinstance(data,dict) else ''
        raise ProviderError({'7':'quota','2':'auth','3':'invalid','4':'access'}.get(code,'temporary'),200,code=int(code) if code.isdigit() else 0,reason='provider_error')
    if len(data['cells'])>50:raise ProviderError('invalid',200,reason='invalid_page')
    return data['cells']

def normalise(row):
    try:
        radio=row['radio'];mcc=int(row['mcc']);mnc=int(row['mnc']);cell=int(row['cellid'])
        tac=int(row.get('tac') or 0)
        area=tac if radio in ('LTE','NR') and tac>0 else int(row.get('lac',row.get('tac')))
        lat=float(row['lat']);lng=float(row['lon']);radius=float(row.get('range') or 0)
        if radio not in ('GSM','UMTS','LTE','NR') or mcc not in (404,405) or not(0<=mnc<=999 and 0<=area<2147483647 and 0<=cell<9223372036854775807 and 6<=lat<=38 and 67<=lng<=99 and math.isfinite(radius)):return None
        # API documentation rounds Indian coordinates to two decimal places.
        # Add an uncertainty allowance; never turn a coarse record into a precise fix.
        return [radio,mcc,mnc,area,cell,0,lng,lat,max(0,radius)+850,max(1,int(row.get('samples') or 1)),1,int(row.get('created') or 0),int(row.get('updated') or 0),0]
    except (ValueError,TypeError,KeyError,OverflowError):return None

def collect(key,bbox,folder=Path('data'),max_pages=1,opener=None):
    bbox=bounds(bbox);folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    if not 1<=max_pages<=20:raise CollectionError('Use 1 to 20 pages per explicit run.')
    checkpoint=folder/'opencellid-checkpoints.json'
    checkpoints=json.loads(checkpoint.read_text(encoding='utf-8')) if checkpoint.exists() else {}
    previous=checkpoints.get(bbox,{});offset=0 if previous.get('complete') else previous.get('nextOffset',0)
    received=stored=pages=0;complete=False
    with closing(sqlite3.connect(folder/'opencellid.sqlite')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS cells(key TEXT PRIMARY KEY,row_json TEXT NOT NULL)')
        for _ in range(max_pages):
            rows=request_page(key,bbox,offset,folder,opener);pages+=1;received+=len(rows)
            for value in rows:
                row=normalise(value)
                if row:
                    identity=':'.join(str(x) for x in row[:5]);db.execute('INSERT OR REPLACE INTO cells VALUES(?,?)',(identity,json.dumps(row)));stored+=1
            db.commit();offset+=len(rows);complete=len(rows)<50
            checkpoints[bbox]={'nextOffset':offset,'complete':complete,'fetchedAt':time.time()}
            checkpoint.write_text(json.dumps(checkpoints,indent=2),encoding='utf-8')
            if complete:break
        total=db.execute('SELECT count(*) FROM cells').fetchone()[0]
        if total:
            target=folder/'opencellid-india.csv.gz';pending=target.with_suffix('.pending')
            with gzip.open(pending,'wt',encoding='utf-8',newline='') as output:
                writer=csv.writer(output);writer.writerow(HEADER)
                for (row,) in db.execute('SELECT row_json FROM cells ORDER BY key'):writer.writerow(json.loads(row))
            pending.replace(target)
    metadata={'pages':pages,'received':received,'accepted':stored,'uniqueCells':total,'completeBox':complete,
        'source':'OpenCellID API','sourceLicense':'CC-BY-SA-4.0','fetchedAt':time.time(),
        'observationDates':'Unknown when created/updated are absent; download time is not observation time.',
        'attribution':'Cell data from OpenCellID, CC BY-SA 4.0. Changes: India filtering and additional rounding uncertainty.'}
    (folder/'opencellid-manifest.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    return metadata

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bbox',required=True);parser.add_argument('--max-pages',type=int,default=1)
    args=parser.parse_args()
    try:print(json.dumps(collect(local_key(),args.bbox,max_pages=args.max_pages),indent=2))
    except CollectionError as error:print(str(error));return 1
    except Exception:print('Collection did not finish. Existing downloaded records remain; no provider body or key is logged.');return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
