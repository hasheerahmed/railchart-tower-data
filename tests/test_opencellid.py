import csv,gzip,hashlib,io,json,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
from pipeline.opencellid import CollectionError,bounds,collect,local_key,request_page,reserve_request

class Reply(io.BytesIO):
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
class Provider:
    def __init__(self,pages):self.pages=iter(pages);self.calls=[]
    def open(self,request,timeout):
        self.calls.append(request.full_url)
        page=next(self.pages)
        if isinstance(page,Exception):raise page
        return Reply(json.dumps(page).encode())

def cell(cid=123,mcc=404):return dict(radio='LTE',mcc=mcc,mnc=45,lac=10,cellid=cid,lat=12.94,lon=77.58,range=500,samples=3)
class CollectorTests(unittest.TestCase):
    def test_real_identity_schema_dedup_and_unknown_observation_age(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);provider=Provider([{'cells':[cell(),cell(),cell(124,405),cell(125,310)]}])
            result=collect('private-fixture','12.936,77.573,12.940,77.580',folder,opener=provider)
            self.assertEqual(result['uniqueCells'],2);self.assertTrue(result['completeBox'])
            with gzip.open(folder/'opencellid-india.csv.gz','rt') as src:rows=list(csv.DictReader(src))
            self.assertEqual(rows[0]['area'],'10');self.assertEqual(rows[0]['cell'],'123');self.assertEqual(rows[0]['updated'],'0');self.assertEqual(float(rows[0]['range']),1350)
            for path in folder.glob('*.json'):self.assertNotIn('private-fixture',path.read_text())
    def test_explicit_budget_and_bad_boxes_stop_before_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            identity=hashlib.sha256(b'fixture').hexdigest()
            (folder/'opencellid-budget.json').write_text(json.dumps({identity:[100000]*1000}))
            with self.assertRaises(CollectionError):reserve_request(folder,'fixture',100001)
            with self.assertRaises(CollectionError):reserve_request(folder,'a-second-key',100001)
            reserve_request(folder,'fixture',200000)
            with self.assertRaises(CollectionError):bounds('12,77,13,78')
            with self.assertRaises(CollectionError):bounds('nan,77,13,78')
    def test_refusal_does_not_retry_or_expose_the_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider=Provider([{'error':'Invalid key secret-fixture'}])
            with self.assertRaises(CollectionError) as error:request_page('secret-fixture','12.93,77.57,12.94,77.58',0,Path(tmp),provider)
            self.assertNotIn('secret-fixture',str(error.exception));self.assertEqual(len(provider.calls),1)
            provider=Provider([urllib.error.HTTPError('https://opencellid.org',429,'refused',{},None)])
            with self.assertRaisesRegex(CollectionError,'429'):request_page('fixture','12.93,77.57,12.94,77.58',0,Path(tmp),provider)
            self.assertEqual(len(provider.calls),1)
    @patch.dict('os.environ',{'OPENCELLID_API_KEY':''})
    def test_partial_pagination_resumes_and_credentials_stay_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'.env').write_text('OPENCELLID_API_KEY=local-fixture')
            self.assertEqual(local_key(folder),'local-fixture')
            result=collect('fixture','12.936,77.573,12.940,77.580',folder,opener=Provider([{'cells':[cell(i) for i in range(50)]}]))
            self.assertFalse(result['completeBox'])
            provider=Provider([{'cells':[cell(999)]}]);result=collect('fixture','12.936,77.573,12.940,77.580',folder,opener=provider)
            self.assertIn('offset=50',provider.calls[0]);self.assertEqual(result['uniqueCells'],51)

if __name__=='__main__':unittest.main()
