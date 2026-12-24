from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase,skipUnless
from unittest.mock import Mock,patch

from jijeokdo import preferences as prefs, order_form as order, ngii


class Orders(TestCase):
    def setUp(self):
        self.values=dict(brthdy='20000101',purpose=order.OPTIONS[3],notice=order.digest('terms'))
        self.tab=Mock()

    def test_datepicker_accepts_exact_calendar_date(self):
        dates=order._birth_values('20000102')
        self.assertEqual(dates,['20000102','2000-01-02'])
        for invalid in ('2000-02-01','2000/01/02','2000-01-02X','2000010',''):
            self.assertNotIn(invalid,dates)
            with self.assertRaises(ValueError):
                order._birth_values(invalid)

    def test_both_fill_and_submit_use_the_same_date_formats(self):
        self.tab.js.side_effect=['terms',True]
        self.assertTrue(order.apply(self.tab,self.values,lambda _:None))
        for call in self.tab.js.call_args_list:
            self.assertIn('dates.includes(',call.args[0])
            self.assertIn('2000-01-01',call.args[0])
            self.assertIn('20000101',call.args[0])

    def test_exact_approved_notice_is_required(self):
        for changed in (None,'manual','', 'changed'):
            with patch.object(order,'fill',return_value=changed):
                self.assertFalse(order.apply(self.tab,self.values,lambda line:None))
        self.tab.js.assert_not_called()

    def test_no_confirmation_from_fill_only(self):
        self.values.pop('notice')
        self.tab.js.return_value='terms'
        self.assertFalse(order.apply(self.tab,self.values,lambda line:None))
        self.tab.js.assert_called_once()
        self.assertIn('onPurchsTitle',self.tab.js.call_args.args[0])
        self.assertNotIn('.click(',self.tab.js.call_args.args[0])

    def test_confirmation_only_after_fill_and_not_on_error(self):
        self.tab.js.side_effect=['terms',True]
        result=[]
        self.assertTrue(order.apply(self.tab,self.values,result.append))
        self.assertEqual(self.tab.js.call_count,2)
        self.assertNotIn(self.values['brthdy'],str(result))
        self.assertNotIn(self.values['purpose'],str(result))
        self.tab.js.side_effect=RuntimeError(self.values['brthdy'])
        self.assertFalse(order.apply(self.tab,self.values,result.append))
        self.assertNotIn(self.values['brthdy'],str(result))

    def test_an_unknown_or_ambiguous_purpose_never_submits(self):
        self.values['purpose']='공사'
        self.assertFalse(order.submit(self.tab,self.values,'terms'))
        self.tab.js.assert_not_called()

    @skipUnless(os.name=='nt','protected profile')
    def test_local_opt_in_and_revocation(self):
        with TemporaryDirectory() as root,patch.dict(os.environ,LOCALAPPDATA=root), \
                patch.object(prefs,'problem',''),patch.object(prefs,'activate'):
            values=dict(prefs.defaults(),auto=True,auto_submit=True,birth='20000101',
                        purpose=order.OPTIONS[0],notice=order.digest('terms'))
            prefs.save(values)
            self.assertTrue(prefs.load()['auto_submit'])
            self.assertNotIn(b'20000101',(prefs.directory()/prefs.NAME).read_bytes())
            prefs.save(dict(values,auto=False))
            for key in ('birth','purpose','auto_submit','notice'):
                self.assertFalse(prefs.load()[key])
