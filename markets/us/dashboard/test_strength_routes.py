import unittest,io,json
from unittest.mock import patch
from app import Handler
import strength_radar as S

class StrengthRoutes(unittest.TestCase):
 def call(self,method,body=None,origin=None,view=''):
  h=object.__new__(Handler);h.path='/api/a-strength'+view;h.headers={'Host':'127.0.0.1:8766'}
  if origin:h.headers['Origin']=origin
  raw=json.dumps(body).encode() if body is not None else b'';h.headers['Content-Length']=str(len(raw));h.rfile=io.BytesIO(raw);out=[];h._send=lambda code,data,mime:out.append((code,json.loads(data)))
  getattr(h,'do_'+method)();return out[0]
 def test_get_never_starts_collection_or_changes_account(self):
  with patch.object(S.SERVICE,'snapshot',return_value={'items':[]}),patch.object(S.SERVICE,'start') as start:
   self.assertEqual(self.call('GET')[0],200);start.assert_not_called()
 def test_tomorrow_view_filters_all_tabs_and_search_lookup(self):
  quality=dict(ma10=9,avg_turnover20=100_000_000,volume_ratio=1.2)
  rows=[dict(code=code,close=10,metrics=dict(quality,amplitude_pct=6)) for code in ('688475','601077','601318')]
  rows.extend([dict(code='600519',close=10,metrics=dict(quality,amplitude_pct=4.99)),
               dict(code='000858',close=9,metrics=dict(quality,amplitude_pct=7)),
               dict(code='600001',close=60,metrics=dict(quality,amplitude_pct=7)),
               dict(code='002226',close=10,metrics=quality)])
  keys=('items','tracking_items','monthly_items','weekly_items','macd_items')
  report={**{key:rows for key in keys},'lookup':{row['code']:{'stage':'data'} for row in rows}}
  with patch.object(S.SERVICE,'snapshot',side_effect=lambda *,project=None:project(report) if project else report),patch.object(S.SERVICE,'start') as start,patch.object(S,'cached_day_amplitude',return_value=5):
   self.assertEqual(self.call('GET')[1]['items'],rows)
   for method,body in [('GET',None),('POST',{})]:
    status,result=self.call(method,body,view='?view=tomorrow')
    self.assertEqual(status,200 if method=='GET' else 202)
    for key in keys:
     self.assertEqual([row['code'] for row in result[key]],['002226'])
     self.assertEqual(result[key][0]['metrics']['amplitude_pct'],5)
    self.assertEqual(list(result['lookup']),['600519','000858','600001','002226'])
    self.assertEqual(result['lookup']['600001']['stage'],'price')
   start.assert_called_once()
 def test_post_is_explicit_and_cross_origin_is_blocked(self):
  with patch.object(S.SERVICE,'start') as start,patch.object(S.SERVICE,'snapshot',return_value={'status':'running'}):
   self.assertEqual(self.call('POST',{})[0],202);start.assert_called_once()
   self.assertEqual(self.call('POST',{},'https://foreign.test')[0],403);self.assertEqual(start.call_count,1)
 def test_scan_rejects_account_fields(self):
  with patch.object(S.SERVICE,'start') as start:
   self.assertEqual(self.call('POST',{'enabled':True})[0],400);start.assert_not_called()
 def test_running_job_is_deduplicated(self):
  service=S.StrengthService()
  with patch('strength_radar.threading.Thread') as worker:
   self.assertTrue(service.start());self.assertFalse(service.start());self.assertEqual(worker.call_count,1)
if __name__=='__main__':unittest.main()
