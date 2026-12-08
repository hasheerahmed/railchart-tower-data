"""Download licensed public inputs/private aggregated coverage without logging secrets."""
import json,os,re,sys,urllib.request,urllib.parse
from pathlib import Path

def download(url,target,limit):
    u=urllib.parse.urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password:raise ValueError('Input URL must use HTTPS.')
    request=urllib.request.Request(url,headers={'User-Agent':'RailChart-Tower-Builder/1.0','Accept':'application/json,application/gzip,*/*'})
    with urllib.request.urlopen(request,timeout=90) as response,Path(target).open('wb') as out:
        count=0
        while block:=response.read(1024*1024):
            count+=len(block)
            if count>limit:raise ValueError('Input exceeded its download budget.')
            out.write(block)

def main():
    folder=Path('data');folder.mkdir(exist_ok=True)
    try:
        geometry=os.environ.get('GEOMETRY_URL','https://elocos.railnet.gov.in/ROUTE/data/geographic-railways.geojson')
        download(geometry,folder/'railways.geojson',32*1024*1024)
        inputs=[]
        # India exports are currently unavailable from OpenCellID. Do not invent their URLs.
        for index,name in enumerate(('TOWER_SOURCE_URL_1','TOWER_SOURCE_URL_2')):
            if url:=os.environ.get(name):
                path=folder/f'source-{index}.csv.gz';download(url,path,1024*1024*1024);inputs.append(str(path))
        coverage=[];project=os.environ.get('SUPABASE_URL','').rstrip('/');key=os.environ.get('SUPABASE_SERVICE_ROLE_KEY','')
        if project and key:
            if not re.fullmatch(r'https://[a-z0-9-]+\.supabase\.co',project):raise ValueError('Use the dedicated Supabase project HTTPS URL.')
            offset=0
            while True:
                body=json.dumps({'p_offset':offset,'p_limit':1000}).encode();request=urllib.request.Request(project+'/rest/v1/rpc/export_tower_coverage',data=body,headers={'apikey':key,'Authorization':'Bearer '+key,'Content-Type':'application/json'})
                with urllib.request.urlopen(request,timeout=40) as response:batch=json.load(response)
                if not isinstance(batch,list):raise ValueError('Coverage export was not an aggregate list.')
                coverage.extend(batch)
                if len(coverage)>200000:raise ValueError('Coverage export exceeded the configured budget.')
                if len(batch)<1000:break
                offset+=1000
            prune=urllib.request.Request(project+'/rest/v1/rpc/prune_tower_observations',data=b'{}',headers={'apikey':key,'Authorization':'Bearer '+key,'Content-Type':'application/json'})
            with urllib.request.urlopen(prune,timeout=20) as response:response.read(100)
        (folder/'coverage.json').write_text(json.dumps(coverage),encoding='utf-8');(folder/'inputs.json').write_text(json.dumps(inputs),encoding='utf-8')
        if not inputs and not coverage:raise ValueError('No licensed tower source or verified crowd coverage is configured.')
        print('Inputs downloaded. Only aggregate record counts will be printed by the builder.')
    except Exception:
        print('Input download failed. Check source availability, licences and repository secrets; previous release remains usable.',file=sys.stderr);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
