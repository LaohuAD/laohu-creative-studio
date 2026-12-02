/* 免费报价状态；只保留当前选择，不把旧请求或未知金额当作本次价格。 */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;if(root)root.CanvasCost=api;})(typeof globalThis==='undefined'?this:globalThis,function(){
    const valid=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
    function symbol(currency,language='zh'){return ({CNY:'¥','¥':'¥',USD:'$',EUR:'€','RH Coin':String(language).startsWith('en')?'RH Coin ':'RH币 '})[currency]||`${currency||''} `;}
    function number(value){return Number(value.toFixed(value<1?4:2)).toString();}
    function amount(value,currency,language='zh'){const sign=symbol(currency,language);return value>0&&value<.0001?`<${sign}0.0001`:`${sign}${number(value)}`;}
    function label(state,language='zh'){
        const en=String(language).startsWith('en');
        if(state?.status==='pending')return en?'Estimating…':'估价中…';
        if(state?.status==='error')return en?'Cost unavailable':'费用未查到';
        if(state?.status==='expired')return en?'Estimate expired':'报价已过期';
        const q=state?.quote;
        if(q?.unknown_count&&valid(q.known_amount)&&q.known_amount>0){
            return `${en?'Known ≈':'已知约 '}${amount(q.known_amount,q.currency,language)} + ${en?'unsettled':'待结算'}`;
        }
        if(!q?.estimate_available||!valid(q.amount)){
            if(q?.reason_code==='missing_input'||q?.reason_code==='invalid_input')return en?'Needs input':'待补充输入';
            if(['authentication','network','rate_limited','upstream_error','invalid_quote'].includes(q?.reason_code))return en?'Cost unavailable':'费用未查到';
            if(q?.reason_code==='model_disabled')return en?'Model disabled':'模型未启用';
            if(q?.reason_code==='local_reference')return en?'Media not ready':'素材待就绪';
            if(['unsupported_operation','no_public_rate','multimodal_usage','media_duration','quote_rejected','dependent_inputs','dynamic_workflow','partial','mixed_currency'].includes(q?.reason_code)){
                return en?'No estimate':'暂无估价';
            }
            if(q?.reason_code==='usage')return en?'Usage billing':'按用量结算';
            return en?'Settled after run':'完成后结算';
        }
        const prefix=q.approximate===false?'':en?'≈ ':'约 ';
        const r=q.range;
        if(r&&valid(r.low)&&valid(r.high)&&r.high>r.low&&(q.confidence==='low'||r.high-r.low>q.amount*.1)){
            return `${prefix}${amount(r.low,q.currency,language)}–${number(r.high)}`;
        }
        return prefix+amount(q.amount,q.currency,language);
    }
    function detail(state, language='zh'){
        const en=String(language).startsWith('en');
        const quote=state?.quote;
        if(quote?.basis==='text_budget'){
            return en
                ? `Public rates, ~${quote.input_tokens_estimated} input tokens and up to ${quote.output_token_budget} assumed output tokens. Actual usage may differ.`
                : `按公开单价估算，输入约 ${quote.input_tokens_estimated} tokens，输出按最多 ${quote.output_token_budget} tokens 计算。实际用量可能不同。`;
        }
        if(quote?.basis==='catalog_history'){
            return en?'Based on past charges for these settings.':'参考相同设置的历史费用，实扣随用量变化。';
        }
        if(quote?.basis==='catalog'){
            return en?'Estimated from published rates. Account pricing may differ.':'按公开价目估算，账户实际价格可能不同。';
        }
        if(!en&&quote?.reason)return quote.reason;
        if(en&&quote&&!quote.estimate_available){
            return ({
                unsupported_operation:'The relay has no quote for this operation.',
                no_public_rate:'The relay has not published a usable rate for this model and input tier.',
                multimodal_usage:'Media usage cannot be estimated reliably before the run.',
                media_duration:'Billing requires a media duration that is not available before the run.',
                quote_rejected:'The relay could not quote these settings or this source task.',
                dependent_inputs:'This step needs a result from an earlier step before it can be quoted.',
                dynamic_workflow:'The workflow does not provide a price before execution.',
            })[quote.reason_code]||label(state,language);
        }
        return '';
    }
    function buttonLabel(state, language='zh'){
        const quote=state?.quote;
        if(state?.status!=='ready'||!quote||
            !(quote.estimate_available&&valid(quote.amount)||quote.unknown_count&&quote.known_amount>0))return '';
        if(quote.reference_only){
            const estimate=label(state,language).replace(/^(约 |≈ )/,'');
            return `${String(language).startsWith('en')?'Ref.':'参考'} ${estimate}`;
        }
        return label(state,language);
    }
    function publicRate(card, language='zh'){
        if(!card)return '';
        const en=String(language).startsWith('en');
        const span=(values,currency)=>{
            const prices=[...new Set(values.filter(valid))].sort((a,b)=>a-b);
            if(!prices.length)return '';
            const low=amount(prices[0],currency,language);
            return prices.length===1?low:`${low}–${amount(prices.at(-1),currency,language)}`;
        };
        const rates=card.rh_llm_prices;
        if(rates?.currency==='CNY'&&Array.isArray(rates.rows)){
            const input=span(rates.rows.filter(row=>row.dimension==='input').map(row=>row.price),'CNY');
            const output=span(rates.rows.filter(row=>row.dimension==='output').map(row=>row.price),'CNY');
            if(input&&output)return en?`Input ${input} · Output ${output} / 1M tokens`:`输入 ${input} · 输出 ${output} / 百万 tokens`;
        }
        const table=card.price_table;
        if(!['request','second'].includes(table?.per)||!Array.isArray(table.rows))return '';
        const prices=span(table.rows.flatMap(row=>[row.low_cny,row.price_cny,row.high_cny]),'CNY');
        if(!prices)return '';
        return en?`Ref. ${prices} / ${table.per}`:`参考 ${prices} / ${table.per==='second'?'秒':'次'}`;
    }
    function aggregate(quotes,multiplier=1){
        const known=quotes.filter(q=>q?.estimate_available&&valid(q.amount));
        const currencies=new Set(known.map(q=>q.currency));
        const unknown=(quotes.length-known.length)*multiplier;
        if(currencies.size!==1)return {estimate_available:false,reason_code:'mixed_or_unknown',unknown_count:quotes.length*multiplier};
        const sum=known.reduce((n,q)=>n+q.amount,0)*multiplier;
        const base={currency:known[0].currency,approximate:known.some(q=>q.approximate!==false),basis:'aggregate',
            unknown_count:unknown,known_amount:sum,estimate_available:unknown===0};
        if(!unknown){
            base.amount=sum;
            base.range={low:known.reduce((n,q)=>n+(q.range?.low??q.amount),0)*multiplier,
                high:known.reduce((n,q)=>n+(q.range?.high??q.amount),0)*multiplier};
            base.confidence=known.some(q=>q.confidence==='low')?'low':'medium';
        }
        return base;
    }
    function recordSettlement(node,taskId,result,expected=1){
        if(!node||!taskId)return;
        const candidates=[result?.settled_usage,result?.raw?.usage,result?.raw?.data?.usage,result?.raw?.task?.usage,result?.raw_usage];
        const usage=candidates.find(u=>u&&valid(u.amount)&&['CNY','¥','USD','EUR','RH Coin'].includes(u.currency));
        node.runSettledCosts ||= {};
        node.runSettledCosts[taskId]=usage?{amount:usage.amount,currency:usage.currency==='¥'?'CNY':usage.currency}:null;
        const values=Object.values(node.runSettledCosts);
        delete node.runSettledCost;
        if(values.length!==expected||values.some(u=>!u)||new Set(values.map(u=>u.currency)).size!==1)return;
        node.runSettledCost={amount:values.reduce((total,u)=>total+u.amount,0),currency:values[0].currency};
    }
    function create({request,onChange=()=>{},delay=450,ttl=60000,clock=Date.now,setTimer=setTimeout,clearTimer=clearTimeout}={}){
        let identity='',payload=null,timer=null,expiry=null,abort=null,sequence=0,state={status:'idle'},finishedAt=0;
        const emit=next=>{state=next;onChange(next);};
        function clear(){sequence++;if(timer!==null)clearTimer(timer);if(expiry!==null)clearTimer(expiry);timer=null;expiry=null;abort?.abort();abort=null;identity='';payload=null;emit({status:'idle'});}
        function update(key,value,{force=false}={}){
            if(!key||!value){clear();return;}
            const next=key+':'+JSON.stringify(value);
            if(!force&&next===identity&&(state.status==='pending'||state.status!=='expired'&&clock()-finishedAt<ttl))return;
            if(timer!==null)clearTimer(timer);
            if(expiry!==null)clearTimer(expiry);
            expiry=null;
            abort?.abort();abort=new AbortController();
            const signal=abort.signal,version=++sequence;
            identity=next;payload={key,value:JSON.parse(JSON.stringify(value))};
            emit({status:'pending'});
            timer=setTimer(async()=>{
                timer=null;
                try{
                    const quote=await request(payload.value,{signal});
                    if(version!==sequence||signal.aborted)return;
                    finishedAt=clock();emit({status:'ready',quote});
                    if(quote?.estimate_available||quote?.known_amount>0)expiry=setTimer(()=>{if(version===sequence)emit({status:'expired'});},ttl);
                }catch(error){
                    if(version!==sequence||signal.aborted)return;
                    finishedAt=clock();emit({status:'error'});
                }
            },delay);
        }
        function refresh(){if(payload)update(payload.key,payload.value,{force:true});}
        function quoteFor(key,value){
            return state.status==='ready'&&clock()-finishedAt<ttl&&identity===key+':'+JSON.stringify(value)
                ? JSON.parse(JSON.stringify(state.quote)):null;
        }
        return {update,refresh,clear,quoteFor,getState:()=>state};
    }
    return {create,label,buttonLabel,detail,publicRate,aggregate,amount,recordSettlement};
});
