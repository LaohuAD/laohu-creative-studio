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
            return `${prefix}${amount(r.low,q.currency,language)}–${r.high<.0001?amount(r.high,q.currency,language):number(r.high)}`;
        }
        return prefix+amount(q.amount,q.currency,language);
    }
    function detail(state, language='zh'){
        const en=String(language).startsWith('en');
        const quote=state?.quote;
        if(quote?.basis==='text_budget'){
            const tier=quote.time_tiered?(en?'Includes peak and off-peak rates. ':'覆盖高峰与低峰两档价格。'):'';
            return tier+(en
                ? `Public rates, ~${quote.input_tokens_estimated} input tokens and up to ${quote.output_token_budget} assumed output tokens. Actual usage may differ.`
                : `按公开单价估算，输入约 ${quote.input_tokens_estimated} tokens，输出按最多 ${quote.output_token_budget} tokens 计算。实际用量可能不同。`);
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
    function priceSpan(values){
        const prices=[...new Set(values.filter(valid))].sort((a,b)=>a-b);
        if(!prices.length)return '';
        const format=v=>v>0&&v<.000001?'<¥0.000001':'¥'+Number(v.toFixed(6));
        const low=format(prices[0]),high=format(prices.at(-1));
        return low===high?low:low+'–'+high;
    }
    function publicRate(card,language='zh'){
        if(!card)return '';
        const en=String(language).startsWith('en');
        if(valid(card.minute_cny))return en?priceSpan([card.minute_cny])+' / audio min':'音频 '+priceSpan([card.minute_cny])+' / 分钟';
        const rates=card.rh_llm_prices;
        if(rates?.currency==='CNY'&&Array.isArray(rates.rows)){
            const rate=key=>priceSpan(rates.rows.filter(row=>row?.dimension===key).map(row=>row.price));
            const input=rate('input'),output=rate('output');
            if(input&&output)return en?`Input ${input} · Output ${output} / 1M tokens`:`输入 ${input} · 输出 ${output} / 百万 tokens`;
        }
        const table=card.price_table;
        if(!['request','second'].includes(table?.per)||!Array.isArray(table.rows))return '';
        const rows=table.rows.filter(row=>valid(row?.price_cny));
        const prices=priceSpan(rows.flatMap(row=>[row.low_cny,row.price_cny,row.high_cny]));
        if(!prices)return '';
        const fixed=rows.every(row=>row.source==='tariff');
        const prefix=fixed?(en?'Tariff ':'标价 '):rows.every(row=>row.source==='history')?(en?'Historical ':'历史参考 '):(en?'Ref. ':'参考 ');
        return prefix+prices+' / '+(en?table.per:table.per==='second'?'秒':'次');
    }
    function billingHint(card,language='zh'){
        const en=String(language).startsWith('en');
        const basis=card?.billing_basis;
        if(!basis)return en?'Model ID missing from price list':'价目中未找到该型号';
        if(basis.settlement==='video_tokens')return en?'Settled by actual video tokens':'按实际视频 token 用量结算';
        const names={duration:['时长','duration'],resolution:['分辨率','resolution'],quality:['质量','quality'],
            audio:['是否带声音','audio'],input_video_duration:['输入视频时长','source duration'],
            reference_input:['参考素材','references'],text_length:['文本长度','text length'],
            size:['尺寸','size'],output_count:['输出数量','output count'],mesh_options:['网格设置','mesh settings'],
            creative_llm:['创意模型','creative model']};
        const drivers=(Array.isArray(basis.drivers)?basis.drivers:[]).map(key=>names[key]?.[+en]).filter(Boolean);
        if(drivers.length)return en?'Depends on '+drivers.join(', '):'按'+drivers.join('、')+'计费';
        if(basis.unit==='generation')return en?'Per request · no published amount':'按次计费，暂无公开金额';
        return en?'Settled by usage · no published rate':'按实际用量结算，暂无公开单价';
    }
    function rateDetails(card,language='zh'){
        if(!card)return [];
        const en=String(language).startsWith('en'),lines=[];
        const rates=card.rh_llm_prices;
        if(rates?.currency==='CNY'&&Array.isArray(rates.rows)){
            const labels={input:['输入','Input'],output:['输出','Output'],cache_read:['缓存读取','Cache read'],
                cache_write:['缓存写入','Cache write'],cache_write_5m:['缓存写入 5 分钟','5m cache write'],cache_write_1h:['缓存写入 1 小时','1h cache write']};
            const tiers={peak:['高峰','Peak'],offpeak:['低峰','Off-peak']};
            for(const row of rates.rows){
                const name=labels[row.dimension]?.[+en];
                if(!name||!valid(row.price))continue;
                const limit=row.end||row.start?(en?'Context ':'上下文 ')+(row.end?(row.start||0)+'–'+row.end:'≥ '+row.start)+' tokens':tiers[row.tier]?.[+en]||'';
                lines.push([[limit,name].filter(Boolean).join(' · '),priceSpan([row.price])]);
            }
            return lines;
        }
        const table=card.price_table;
        if(!Array.isArray(table?.rows))return [];
        const ref={none:['无参考','No reference'],image:['参考图','Image reference'],video:['参考视频','Video reference']};
        const quality={low:['低','Low'],medium:['中','Medium'],high:['高','High'],xhigh:['超高','Extra high'],auto:['自动','Auto']};
        for(const row of table.rows){
            if(!valid(row.price_cny))continue;
            const p=row.params||{};
            const terms=[p.resolution,p.duration&&(p.duration+(en?' s':' 秒')),ref[p.reference]?.[+en],
                p.quality&&((en?'Quality ':'质量 ')+(quality[p.quality]?.[+en]||p.quality)),
                p.audio&&(p.audio==='on'?(en?'Audio on':'有声'):(en?'Audio off':'无声')),
                p.input_video_count!=null&&((en?'Input videos ':'视频数 ')+p.input_video_count),
                p.max_mode!=null&&(String(p.max_mode)==='true'?(en?'Max on':'开启 Max'):(en?'Max off':'关闭 Max')),
                p.speed&&((en?'Speed ':'速度 ')+p.speed),row.incomplete&&(en?'Sample':'样本')].filter(Boolean);
            if(!terms.length&&table.rows.length===1)continue;
            lines.push([terms.join(' · ')||(en?'Other settings':'其他设置'),priceSpan([row.low_cny,row.price_cny,row.high_cny])]);
        }
        return lines;
    }
    function createPriceFeed(onChange){
        let pending=null,expires=0,feed={status:'loading',models:{}};
        async function refresh(force=false){
            if(pending)return pending;
            if(!force&&Date.now()<expires)return;
            pending=fetch('/api/laohu/model-prices'+(force?'?refresh=true':''),{cache:'no-store'}).then(async response=>{
                if(!response.ok)throw Error('pricing');
                const data=await response.json();
                if(!data?.models||!Object.keys(data.models).length)throw Error('pricing');
                feed={...data,status:data.status||'ready'};
            }).catch(()=>{feed={status:'unavailable',models:{}};}).then(()=>{
                expires=Date.now()+(feed.status==='ready'?300000:15000);
                onChange(feed);
            }).finally(()=>{pending=null;});
            return pending;
        }
        function describe(model,language='zh'){
            const en=String(language).startsWith('en');
            if(feed.status==='loading')return en?'Loading rates…':'正在读取价目…';
            if(feed.status==='unavailable')return en?'Price list unavailable':'暂时无法读取价目';
            const card=feed.models[model];
            const rate=publicRate(card,language);
            const hint=rate?'':billingHint(card,language);
            const extra=!rate&&card?.billing_basis?.drivers?.length?(en?' · No published price':'，暂无公开金额'):'';
            return (feed.status==='stale'?(en?'Cached · ':'缓存 · '):'')+(rate||hint+extra);
        }
        return {refresh,describe,get:()=>feed};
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
    return {create,label,buttonLabel,detail,publicRate,billingHint,rateDetails,createPriceFeed,aggregate,amount,recordSettlement};
});
