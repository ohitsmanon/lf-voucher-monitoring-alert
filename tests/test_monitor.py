import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import monitor

NOW = datetime(2026,12,1,12,tzinfo=timezone.utc)
OFFICIAL = "https://training.linuxfoundation.org/promo/"
TRACKER = "https://github.com/techiescamp/linux-foundation-coupon"
CFG = {"minimum_discount":50, "scope":"all_bundles", "include_terms":[]}
TERMS = "<p>Restrictions: This promotion is available between November 27, 2026 and December 7, 2026, 23:59 UTC. Valid purchases only.</p>"
def extract(html,url=OFFICIAL,cfg=CFG,now=NOW):
    return monitor.extract(monitor.Page(html),url,cfg,now)

class Tests(unittest.TestCase):
    def test_exact_official_group(self):
        deals=extract("<h1>Save up to 65%</h1><h2>Cert Only Bundles (7)</h2><p>Save 60%. Copy Code: BFCM26BUN</p><h2>CKA + CKS Exam Bundle</h2><p>Buy now</p>"+TERMS)
        self.assertTrue(any(d.percent==60 and d.code=="BFCM26BUN" for d in deals))
    def test_other_bundle_qualifies(self):
        deals=extract("<h2>Kubestronaut Bundles</h2><p>Save 50%. Use code KUBE50 at checkout.</p>"+TERMS)
        self.assertEqual(deals[0].percent,50)
    def test_40_rejected(self):
        self.assertFalse(extract("<h2>Cert Only Bundles</h2><p>Save 40%. Copy Code: GLIDE26</p>"+TERMS))
    def test_maximum_rejected(self):
        self.assertFalse(extract("<h2>Cert Only Bundles</h2><p>Save up to 65%. Copy Code: MAX65</p>"+TERMS))
    def test_expired(self):
        self.assertFalse(extract("<h2>Cert Only Bundles</h2><p>Save 60%. Copy Code: OLD60</p>"+TERMS,now=datetime(2026,12,16,tzinfo=timezone.utc)))
    def test_future(self):
        self.assertFalse(extract("<h2>Power Bundles</h2><p>Save 60%. Copy Code: FUTURE60</p>"+TERMS,now=datetime(2026,11,26,tzinfo=timezone.utc)))
    def test_missing_expiry(self):
        self.assertFalse(extract("<h2>Cert Only Bundles</h2><p>Save 60%. Copy Code: UNKNOWN60</p>"))
    def test_unrelated_offer_rejected(self):
        self.assertFalse(extract("<h2>Cert Only Bundles</h2><p>20% off bundles.</p><h2>Individual exams</h2><p>Save 60%. Copy Code: SINGLE60</p>"+TERMS))
    def test_tracker_expired_section(self):
        self.assertFalse(extract("<h2>Sale (Expired)</h2><p>60% off bundles. Use code OLD60.</p><p>Offer ends December 7, 2026.</p>",TRACKER))
    def test_tracker_exact_scope(self):
        deals=extract("<h2>December sale</h2><p>Get 55% off certification bundles with code NEW55.</p><p>Offer ends December 7, 2026.</p>",TRACKER)
        self.assertEqual(deals[0].code,"NEW55")
    def test_scope(self):
        cfg={**CFG,"scope":"cka_cks"}
        self.assertFalse(extract("<h2>CKA + CKAD Exam Bundle</h2><p>Save 60%. Copy Code: NEW60</p>"+TERMS,cfg=cfg))
        self.assertTrue(extract("<h2>CKA + CKAD + CKS Exam Bundle</h2><p>Save 60%. Copy Code: NEW60</p>"+TERMS,cfg=cfg))
    def test_category_lists_named_cka_cks(self):
        cfg={**CFG,"scope":"cka_cks"}
        html="<h2>Cert Only Bundles (7)</h2><p>Save 60%. Copy Code: NEW60</p><h2>CKA + CKS Exam Bundle</h2><h2>CKA + CKAD Exam Bundle</h2>"+TERMS
        ds=extract(html,cfg=cfg)
        self.assertTrue(any("CKA + CKS" in d.name for d in ds))
    def test_myt_and_cutoff(self):
        start,end=monitor.dates("Restrictions: between November 27, 2026 and December 7, 2026, 23:59 UTC.")
        self.assertEqual(end.isoformat(),"2026-12-07T23:59:59+00:00")
        self.assertTrue(monitor.active(start,end,end))
    def test_cross_range(self):
        start,end=monitor.dates("from November 27 to December 7, 2026")
        self.assertEqual(start.day,27)
        self.assertEqual(end.day,7)
    def test_date_range(self):
        start,end=monitor.dates("December 15–18, 2026")
        self.assertEqual(start.day,15)
        self.assertEqual(end.day,18)
    def test_dedup(self):
        a=monitor.Deal("CKA+CKS","ABC50",50,NOW,OFFICIAL)
        b=monitor.Deal("CKA+CKS+CKAD","abc50",50.0,NOW,TRACKER)
        self.assertEqual(a.key,b.key)
    def test_state_file(self):
        with TemporaryDirectory() as temp:
            p=Path(temp)/"alerts.json"
            monitor.save_state(p,{"sent":{"key":{"ntfy":"timestamp"}}})
            self.assertIn("ntfy",p.read_text())
            self.assertFalse(p.with_suffix(".tmp").exists())
    def test_delivery_retries_only_failed_channel(self):
        with TemporaryDirectory() as temp:
            state=Path(temp)/"alerts.json"
            config=Path(temp)/"config.json"
            config.write_text(json.dumps(CFG))
            args=["monitor.py","--mode","scan","--state",str(state),"--config",str(config)]
            deal=monitor.Deal("Cert bundles","ABC50",50,NOW,OFFICIAL)
            def deliver(channel,*args):
                if channel=="gmail":
                    raise RuntimeError("simulated failure")
            with patch("sys.argv",args), patch.object(monitor,"configured",return_value=["ntfy","gmail"]), patch.object(monitor,"collect",return_value=([deal],[],1)):
                with patch.object(monitor,"notify",side_effect=deliver) as send:
                    self.assertEqual(monitor.main(),1)
                    self.assertEqual(send.call_count,2)
                self.assertIn("ntfy",json.loads(state.read_text())["sent"][deal.key])
                with patch.object(monitor,"notify") as send:
                    self.assertEqual(monitor.main(),0)
                    self.assertEqual(send.call_count,1)
                    self.assertEqual(send.call_args.args[0],"gmail")
                with patch.object(monitor,"notify") as send:
                    self.assertEqual(monitor.main(),0)
                    send.assert_not_called()
    def test_no_secrets(self):
        with patch.dict("os.environ",{},clear=True):
            self.assertEqual(monitor.configured(),[])
    def test_partial_gmail_rejected(self):
        with patch.dict("os.environ",{"GMAIL_USER":"test@example.com"},clear=True):
            with self.assertRaises(ValueError):
                monitor.configured()

if __name__=="__main__":
    unittest.main()
