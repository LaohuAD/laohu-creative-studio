"""费用按钮的异步隔离、过期、精度和部分报价行为，不触发模型。"""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CanvasCostFrontendTests(unittest.TestCase):
    def run_js(self, source):
        self.assertTrue((ROOT / 'static/js/canvas-cost.js').exists(), '缺少费用状态控制器')
        prelude = "const c=require('./static/js/canvas-cost.js');const assert=require('node:assert/strict');\n"
        out = subprocess.run(['node', '-e', prelude + source], cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_amount_and_unknown_labels_never_fake_zero_or_hide_small_cost(self):
        result = self.run_js("""
const q=x=>c.label({status:'ready',quote:x},'zh');
for(const reason_code of ['authentication','network','rate_limited','upstream_error','invalid_quote'])assert.equal(q({estimate_available:false,reason_code}),'费用未查到');
for(const reason_code of ['missing_input','invalid_input','model_disabled','local_reference']){
    assert.equal(c.buttonLabel({status:'ready',quote:{estimate_available:false,reason_code}}),'');
}
assert.equal(c.buttonLabel({status:'ready',quote:{reference_only:true,estimate_available:true,amount:.044,currency:'CNY'}}),'参考 ¥0.044');
console.log(JSON.stringify({small:q({estimate_available:true,amount:.026774,currency:'CNY',approximate:true}),
zero:q({estimate_available:true,amount:0,currency:'CNY',approximate:false}),
unknown:q({estimate_available:false}),pending:c.label({status:'pending'},'zh'),
tiny:q({estimate_available:true,amount:.000002,currency:'CNY',approximate:true}),
range:q({estimate_available:true,amount:2,currency:'CNY',confidence:'low',range:{low:1,high:3}})}));
""")
        self.assertEqual(result['small'], '约 ¥0.0268')
        self.assertEqual(result['zero'], '¥0')
        self.assertEqual(result['unknown'], '完成后结算')
        self.assertEqual(result['pending'], '估价中…')
        self.assertEqual(result['tiny'], '约 <¥0.0001')
        self.assertEqual(result['range'], '约 ¥1–3')

    def test_debounce_and_late_responses_cannot_replace_new_selection(self):
        result = self.run_js("""
(async()=>{
let states=[],requests=[],pending=[];
let timers=new Map(),id=0;
const controller=c.create({onChange:s=>states.push(s),setTimer:(fn,ms)=>{timers.set(++id,{fn,ms});return id;},clearTimer:i=>timers.delete(i),
request:(payload,{signal})=>new Promise(resolve=>{requests.push({payload,signal});pending.push(resolve);})});
const flush=async()=>{for(const [i,t] of [...timers]){if(t.ms>=1000)continue;timers.delete(i);t.fn();}await new Promise(r=>setImmediate(r));};
controller.update('node-a',{resolution:'1k'});controller.update('node-a',{resolution:'2k'});await flush();
assert.equal(requests.length,1);assert.equal(requests[0].payload.resolution,'2k');
controller.update('node-b',{resolution:'1k'});assert.equal(states.at(-1).status,'pending');await flush();
assert.equal(requests[0].signal.aborted,true);
pending[1]({estimate_available:true,amount:2,currency:'CNY'});await flush();
pending[0]({estimate_available:true,amount:99,currency:'CNY'});await flush();
assert.equal(states.at(-1).quote.amount,2);
controller.update('node-b',{resolution:'1k'});await flush();assert.equal(requests.length,2);
assert.equal(controller.quoteFor('node-b',{resolution:'1k'}).amount,2);
assert.equal(controller.quoteFor('node-b',{resolution:'2k'}),null);
for(const t of timers.values())if(t.ms>=1000)t.fn();
assert.equal(states.at(-1).status,'expired');
assert.equal(controller.quoteFor('node-b',{resolution:'1k'}),null);
controller.clear();assert.equal(states.at(-1).status,'idle');
console.log(JSON.stringify({passed:true}));
})().catch(e=>{console.error(e);process.exitCode=1;});
""")
        self.assertTrue(result['passed'])

    def test_failures_and_expired_quotes_can_be_refreshed(self):
        result = self.run_js("""
(async()=>{
let now=1,n=0,state;
const controller=c.create({delay:0,ttl:50,clock:()=>now,onChange:s=>state=s,
request:async()=>{if(++n===1)throw Error('offline');return {estimate_available:true,amount:n,currency:'CNY'};}});
const tick=()=>new Promise(r=>setTimeout(r,5));
controller.update('a',{count:1});await tick();assert.equal(state.status,'error');
controller.refresh();await tick();assert.equal(state.quote.amount,2);
now=100;controller.update('a',{count:1});await tick();assert.equal(state.quote.amount,3);
controller.clear();console.log(JSON.stringify({passed:true}));
})().catch(e=>{console.error(e);process.exitCode=1;});
""")
        self.assertTrue(result['passed'])

    def test_public_prices_show_units_modes_tiers_and_missing_rates(self):
        result = self.run_js("""
const card={billing_basis:{unit:'image',drivers:['resolution']},price_table:{per:'request',rows:[
    {price_cny:.02,params:{resolution:'1k',reference:'none'},source:'history'},
    {price_cny:.04,params:{resolution:'2k',reference:'image'},source:'history'}]}};
assert.equal(c.publicRate(card),'历史参考 ¥0.02–¥0.04 / 次');
assert.deepEqual(c.rateDetails(card),[['1k · 无参考','¥0.02'],['2k · 参考图','¥0.04']]);
assert.equal(c.publicRate({minute_cny:.063}),'音频 ¥0.063 / 分钟');
assert.equal(c.publicRate({price_table:{per:'second',rows:[{source:'tariff',price_cny:0}]}}),'标价 ¥0 / 秒');
assert.equal(c.publicRate({price_table:{per:'request',rows:[{price_cny:null}]}}),'');
assert.ok(!c.publicRate({price_table:{per:'request',rows:[{price_cny:1e-10}]}}).includes('¥0 /'));
const text={rh_llm_prices:{currency:'CNY',rows:[
 {dimension:'input',price:1,end:100},{dimension:'output',price:4,end:100},
 {dimension:'input',price:2,start:101},{dimension:'output',price:8,start:101}]}};
assert.equal(c.publicRate(text,'en'),'Input ¥1–¥2 · Output ¥4–¥8 / 1M tokens');
assert.match(c.rateDetails(text)[2][0],/≥ 101/);
assert.match(c.billingHint(card),/分辨率/);
assert.match(c.billingHint(null),/未找到/);
console.log(JSON.stringify({passed:true}));
""")
        self.assertTrue(result['passed'])

    def test_public_feed_shares_reads_and_retries_without_exposing_old_prices(self):
        result = self.run_js("""
(async()=>{
const calls=[];let updated=0;
global.fetch=async url=>{
    calls.push(url);
    if(calls.length===2)throw Error('offline');
    return {ok:true,json:async()=>({status:'stale',models:{m:{minute_cny:.063}}})};
};
const feed=c.createPriceFeed(()=>updated++);
await Promise.all([feed.refresh(),feed.refresh(),feed.refresh()]);
await feed.refresh();
assert.equal(calls.length,1);
assert.equal(feed.describe('m'),'缓存 · 音频 ¥0.063 / 分钟');
await feed.refresh(true);
assert.equal(calls[1],'/api/laohu/model-prices?refresh=true');
assert.equal(feed.describe('m'),'暂时无法读取价目');
assert.equal(updated,2);
console.log(JSON.stringify({passed:true}));
})().catch(e=>{console.error(e);process.exitCode=1;});
""")
        self.assertTrue(result['passed'])

    def test_partial_quote_and_different_currencies_are_never_full_total(self):
        result = self.run_js("""
const a={estimate_available:true,amount:.5,currency:'CNY',approximate:true};
const part=c.aggregate([a,{estimate_available:false}],3);
const mixed=c.aggregate([a,{...a,currency:'USD'}]);
console.log(JSON.stringify({part,mixed,label:c.label({status:'ready',quote:part},'zh')}));
""")
        self.assertEqual(result['part']['known_amount'], 1.5)
        self.assertEqual(result['part']['unknown_count'], 3)
        self.assertFalse(result['part']['estimate_available'])
        self.assertFalse(result['mixed']['estimate_available'])
        self.assertIn('待结算', result['label'])

    def test_settlement_keeps_tasks_distinct_and_duplicate_poll_is_idempotent(self):
        result = self.run_js("""
const node={};
c.recordSettlement(node,'a',{settled_usage:{amount:.04,currency:'CNY'}},2);
assert.equal(node.runSettledCost,undefined);
c.recordSettlement(node,'a',{settled_usage:{amount:.04,currency:'CNY'}},2);
c.recordSettlement(node,'b',{raw:{data:{usage:{amount:.06,currency:'¥'}}}},2);
assert.equal(node.runSettledCost.amount,.1);
c.recordSettlement(node,'b',{raw_usage:{total_tokens:100}},2);
assert.equal(node.runSettledCost,undefined);
console.log(JSON.stringify({passed:true}));
""")
        self.assertTrue(result['passed'])


if __name__ == '__main__':
    unittest.main()
