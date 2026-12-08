import gzip,json,sqlite3,tempfile,unittest
from pathlib import Path
from pipeline.build import build

class BuilderTest(unittest.TestCase):
 def test_twenty_km_corridor_radio_identity_and_private_aggregate_threshold(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);geometry=root/'rail.json';geometry.write_text(json.dumps({'type':'LineString','coordinates':[[77,13],[77.1,13]]}))
   csv=root/'cells.csv';csv.write_text('LTE,404,1,1,2,0,77.05,13.15,500,5,1,1,100\nLTE,405,1,1,3,0,77.05,13.25,500,5,1,1,100\nLTE,310,1,1,4,0,77.05,13,500,5,1,1,100\n')
   coverage=[dict(radio='LTE',mcc=404,mnc=1,area=1,cell=2,lat=13,lng=77.02,contributors=3,days=2,samples=5,seen_day='2026-12-01'),dict(radio='LTE',mcc=404,mnc=1,area=1,cell=99,lat=13,lng=77.02,contributors=1,days=2,samples=100,seen_day='2026-12-01')]
   result=build([csv],geometry,root/'out',coverage)
   self.assertEqual(result['cellCount'],1);self.assertEqual(result['coverageCount'],1)
   db=sqlite3.connect(root/'out/towers.db');self.assertEqual(db.execute('pragma integrity_check').fetchone()[0],'ok');self.assertGreater(db.execute('select offset_m from route_cells').fetchone()[0],15000);db.close()
   with gzip.open(root/'out/towers.db.gz','rb') as f:self.assertTrue(f.read(16).startswith(b'SQLite format 3'))
 def test_empty_or_unlicensed_input_does_not_replace_good_release(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);geo=root/'rail.json';geo.write_text('{"type":"LineString","coordinates":[[77,13],[77.1,13]]}')
   out=root/'out';out.mkdir();(out/'towers.db').write_bytes(b'known good')
   with self.assertRaises(ValueError):build([],geo,out)
   self.assertEqual((out/'towers.db').read_bytes(),b'known good')
   with self.assertRaises(ValueError):build([],geo,out,source_license='Unknown')

if __name__=='__main__':unittest.main()
