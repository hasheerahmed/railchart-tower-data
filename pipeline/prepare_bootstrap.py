"""One-time release preparation on the owner's machine; never copies the .env file."""
import gzip,json
from pathlib import Path
from pipeline.automate import keys,status
from pipeline.hosted import pack

def main():
    folder=Path('bootstrap');folder.mkdir(exist_ok=True)
    meta=pack('data/collector.sqlite',folder/'collector.state.gz',keys())
    (folder/'state.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf-8')
    (folder/'summary.json').write_text(json.dumps(status('data/collector.sqlite'),indent=2)+'\n',encoding='utf-8')
    for name in ('railways.geojson','12629-ypr-pune.geojson'):
        with (folder/(name+'.gz')).open('wb') as output:
            with gzip.GzipFile(fileobj=output,mode='wb',mtime=0) as dst:dst.write(Path('data',name).read_bytes())
    print('Public bootstrap prepared and checked for configured credentials. No network calls made.')

if __name__=='__main__':main()
