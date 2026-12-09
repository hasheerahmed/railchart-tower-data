import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pipeline.collect_route import route_plan,run
from pipeline.opencellid import CollectionError,bounds

def geometry(path,coords):
    path.write_text(json.dumps({'type':'FeatureCollection','features':[{'type':'Feature','properties':{'trainNo':'12629','from':'YPR','to':'PUNE'},'geometry':{'type':'LineString','coordinates':coords}}]}))

class RouteCollectorTests(unittest.TestCase):
    def test_plan_follows_line_and_keeps_small_area_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            route=Path(tmp)/'route.json';geometry(route,[[77.55,13.02],[77.55,13.06],[77.60,13.06]])
            plan,meta=route_plan(route)
            self.assertGreater(len(plan),2);self.assertEqual(meta['trainNo'],'12629')
            self.assertEqual(len(set(row['id'] for row in plan)),len(plan))
            self.assertEqual([r['order'] for r in plan],sorted(r['order'] for r in plan))
            for row in plan:self.assertEqual(bounds(row['bbox']),row['bbox'])
            geometry(route,[[77,13],[77,15]])
            with self.assertRaises(CollectionError):route_plan(route)
    def test_route_search_resumes_and_never_calls_api_again_for_completed_areas(self):
        with tempfile.TemporaryDirectory() as tmp:
            route=Path(tmp)/'route.json';geometry(route,[[77.55,13.02],[77.55,13.06]])
            cell={'radio':'LTE','mcc':404,'mnc':45,'lac':1,'cellid':9,'lat':13.02,'lon':77.55,'range':500}
            with patch('pipeline.collect_route.local_key',return_value='fixture'),patch('pipeline.collect_route.request_page',return_value=[cell]) as request:
                first=run(route,Path(tmp)/'data',max_requests=20,workers=1)
                self.assertEqual(first['areasComplete'],first['totalAreas']);self.assertEqual(first['uniqueCells'],1)
                count=request.call_count
                second=run(route,Path(tmp)/'data',max_requests=20,workers=1)
                self.assertEqual(second['runRequests'],0);self.assertEqual(request.call_count,count)
                self.assertNotIn('fixture',(Path(tmp)/'data/12629-collection-summary.json').read_text())
    def test_refusal_stops_without_retrying_or_claiming_complete_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            route=Path(tmp)/'route.json';geometry(route,[[77.55,13.02],[77.55,13.06]])
            with patch('pipeline.collect_route.local_key',return_value='fixture'),patch('pipeline.collect_route.request_page',side_effect=CollectionError('Provider refused')) as request:
                result=run(route,Path(tmp)/'data',max_requests=20,workers=1)
                self.assertEqual(request.call_count,1);self.assertEqual(result['areasComplete'],0);self.assertTrue(result['failures'])

if __name__=='__main__':unittest.main()
