/* 模型 HTTP 边界：只提交一次，取消直传，调用方决定任务和界面状态。 */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;if(root)root.CanvasModelClient=api;})(typeof globalThis==='undefined'?this:globalThis,function(){
    function create({request=globalThis.fetch,errorMessage}={}){
        async function post(endpoint,payload,{signal}={}){
            const body = JSON.stringify(payload);
            let response;
            try {
                response = await request(endpoint, {method:'POST', headers:{'Content-Type':'application/json'}, body, signal});
            } catch (cause) {
                if(signal?.aborted || cause?.name === 'AbortError') throw cause;
                throw new Error('连接工作台时未取得回执。请检查本地服务是否在线，再按运行记录核对受理状态。', {cause});
            }
            if(!response.ok){
                const detail=errorMessage?await errorMessage(response):await response.text();
                const error=new Error(detail||`HTTP ${response.status}`);error.status=response.status;throw error;
            }
            try {
                return await response.json();
            } catch (cause) {
                if(signal?.aborted || cause?.name === 'AbortError') throw cause;
                throw new Error(`工作台返回 HTTP ${response.status}，但无法读取任务回执。请先查看原运行记录。`, {cause});
            }
        }
        async function submitMany(endpoint,payload,count,options={}){
            if(!Number.isInteger(count)||count<1||count>8)throw Error('无效提交数量 / Invalid submission count');
            return Promise.allSettled(Array.from({length:count},()=>post(endpoint,payload,options)));
        }
        return {post,submitMany};
    }
    return {create};
});
