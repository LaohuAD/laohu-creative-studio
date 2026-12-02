/* 同一画布多标签同步：只处理可持久化数据，不依赖 DOM、网络或画布运行时。 */
(function(root, factory){
    const api = factory();
    if(typeof module === 'object' && module.exports) module.exports = api;
    if(root) root.CanvasSync = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function(){
    'use strict';

    const MISSING = Symbol('canvas-sync-missing');
    const LOCAL_ONLY_KEYS = new Set(['viewport', 'selection', 'selectedId', 'selectedIds', 'selectedImage', 'playback']);
    const COLLECTION_FIELDS = new Set(['images', 'resultVersions', 'creationTasks', 'pendingTasks', 'tasks', 'logs']);

    function clone(value){
        if(value === MISSING) return MISSING;
        if(value === undefined || value === null) return value;
        try { return JSON.parse(JSON.stringify(value)); }
        catch(_) { return value; }
    }
    function has(object, key){ return Boolean(object && Object.prototype.hasOwnProperty.call(object, key)); }
    function isObject(value){ return Boolean(value && typeof value === 'object' && !Array.isArray(value)); }
    function canonical(value){
        if(value === MISSING) return '__canvas_sync_missing__';
        if(Array.isArray(value)) return value.map(canonical);
        if(isObject(value)) return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
        return value;
    }
    function equal(left, right){
        if(left === MISSING || right === MISSING) return left === right;
        return JSON.stringify(canonical(left)) === JSON.stringify(canonical(right));
    }
    function positiveInteger(value, fallback=0){
        if(typeof value === 'boolean') return fallback;
        const number = Number(value);
        return Number.isInteger(number) && number > 0 ? number : fallback;
    }
    function pathFor(path, key){ return path ? `${path}.${key}` : String(key); }
    function conflict(conflicts, path, base, local, remote, kind='field', pathParts=[]){
        conflicts.push({path, pathParts:clone(pathParts), kind, base:clone(base), local:clone(local), remote:clone(remote)});
    }

    // 没有 id 的历史连线用内容生成可重复的键；有 id 的新连线始终优先使用真实 id。
    function shortHash(value){
        let hash = 2166136261;
        for(const char of String(value)){
            hash ^= char.charCodeAt(0);
            hash = Math.imul(hash, 16777619);
        }
        return (hash >>> 0).toString(36);
    }
    function connectionId(connection){
        if(connection?.id) return String(connection.id);
        const identity = {
            from:connection?.from || connection?.source || '',
            to:connection?.to || connection?.target || '',
            kind:connection?.kind || 'flow',
            sourceResultId:connection?.sourceResultId || connection?.source_result_id || '',
            sourceMediaKey:connection?.sourceMediaKey || connection?.source_media_key || '',
            sourceVersionId:connection?.sourceVersionId || connection?.source_version_id || '',
            targetFieldKey:connection?.targetFieldKey || connection?.target_field_key || ''
        };
        return `edge_${shortHash(JSON.stringify(canonical(identity)))}`;
    }
    function entityId(item, kind, index){
        if(kind === 'connection') return connectionId(item);
        if(item?.id !== undefined && item?.id !== null && String(item.id)) return String(item.id);
        if(item?.resultId || item?.result_id) return `result:${item.resultId || item.result_id}`;
        if(item?.taskId || item?.task_id) return `task:${item.taskId || item.task_id}`;
        if(item?.url) return `url:${item.url}`;
        return `index:${index}`;
    }
    function mapEntities(items, kind){
        const map = new Map();
        (Array.isArray(items) ? items : []).forEach((item, index) => {
            if(item === undefined || item === null) return;
            const key = entityId(item, kind, index);
            if(!map.has(key)) map.set(key, {item, index});
        });
        return map;
    }
    function insertBySourceOrder(currentItems, sourceItems, value, keyFor){
        const current=Array.isArray(currentItems)?currentItems.slice():[];
        const source=Array.isArray(sourceItems)?sourceItems:[];
        const targetKey=keyFor(value);
        if(current.some(item=>keyFor(item)===targetKey)) return current;
        const sourceIndex=source.findIndex(item=>keyFor(item)===targetKey);
        if(sourceIndex<0) return [...current,clone(value)];
        for(let index=sourceIndex-1;index>=0;index--){
            const anchorKey=keyFor(source[index]);
            const currentIndex=current.findIndex(item=>keyFor(item)===anchorKey);
            if(currentIndex>=0){
                current.splice(currentIndex+1,0,clone(value));
                return current;
            }
        }
        for(let index=sourceIndex+1;index<source.length;index++){
            const anchorKey=keyFor(source[index]);
            const currentIndex=current.findIndex(item=>keyFor(item)===anchorKey);
            if(currentIndex>=0){
                current.splice(currentIndex,0,clone(value));
                return current;
            }
        }
        current.push(clone(value));
        return current;
    }
    function collectionField(pathParts=[]){
        const last=(Array.isArray(pathParts)?pathParts:[]).at(-1);
        return last?.kind==='property'&&COLLECTION_FIELDS.has(String(last.key||''));
    }
    function mergeArray(base, local, remote, path, conflicts, pathParts=[]){
        const values = [base, local, remote];
        if(values.some(value => value !== MISSING && !Array.isArray(value))) return mergeValue(base, local, remote, path, conflicts, pathParts);
        if(equal(local, remote)) return clone(local);
        if(equal(local, base)) return clone(remote);
        if(equal(remote, base)) return clone(local);
        const all = [...(Array.isArray(local) ? local : []), ...(Array.isArray(remote) ? remote : []), ...(Array.isArray(base) ? base : [])];
        const entityLike = all.every(item => item === null || item === undefined || isObject(item))
            && all.some(item => item && (item.id || item.url || item.resultId || item.result_id || item.taskId || item.task_id));
        if(!entityLike){
            conflict(conflicts, path, base, local, remote, 'field', pathParts);
            return clone(local);
        }
        const baseMap = mapEntities(base, 'item');
        const localMap = mapEntities(local, 'item');
        const remoteMap = mapEntities(remote, 'item');
        const order = [];
        const seen = new Set();
        [localMap, remoteMap, baseMap].forEach(map => map.forEach((_, key) => {
            if(!seen.has(key)){ seen.add(key); order.push(key); }
        }));
        const merged = [];
        order.forEach(key => {
            const baseItem = baseMap.get(key)?.item ?? MISSING;
            const localItem = localMap.get(key)?.item ?? MISSING;
            const remoteItem = remoteMap.get(key)?.item ?? MISSING;
            const entityKind = pathParts[pathParts.length - 1]?.key === 'connections' ? 'connection' : 'item';
            const value = mergeEntityValue(
                baseItem, localItem, remoteItem, `${path}.${key}`, conflicts,
                [...pathParts, {kind:'entity', entityKind, id:key}]
            );
            if(value !== MISSING) merged.push(value);
        });
        return merged;
    }
    function mergeObject(base, local, remote, path, conflicts, pathParts=[]){
        const result = {};
        const keys = new Set([
            ...(isObject(base) ? Object.keys(base) : []),
            ...(isObject(local) ? Object.keys(local) : []),
            ...(isObject(remote) ? Object.keys(remote) : [])
        ]);
        keys.forEach(key => {
            const value = mergeValue(
                isObject(base) && has(base, key) ? base[key] : MISSING,
                isObject(local) && has(local, key) ? local[key] : MISSING,
                isObject(remote) && has(remote, key) ? remote[key] : MISSING,
                pathFor(path, key),
                conflicts,
                [...pathParts, {kind:'property', key}]
            );
            if(value !== MISSING) result[key] = value;
        });
        return result;
    }
    function mergeEntityValue(base, local, remote, path, conflicts, pathParts=[]){
        const localPresent = local !== MISSING;
        const remotePresent = remote !== MISSING;
        const basePresent = base !== MISSING;
        if(!localPresent && !remotePresent) return MISSING;
        if(!basePresent){
            if(!localPresent) return clone(remote);
            if(!remotePresent) return clone(local);
            if(equal(local, remote)) return clone(local);
            if(isObject(local) && isObject(remote)) return mergeObject(MISSING, local, remote, path, conflicts, pathParts);
            conflict(conflicts, path, MISSING, local, remote, 'new-vs-new', pathParts);
            return clone(local);
        }
        if(!localPresent){
            if(equal(remote, base)) return MISSING;
            conflict(conflicts, path, base, MISSING, remote, 'delete-vs-edit', pathParts);
            return MISSING;
        }
        if(!remotePresent){
            if(equal(local, base)) return MISSING;
            conflict(conflicts, path, base, local, MISSING, 'delete-vs-edit', pathParts);
            return clone(local);
        }
        return mergeValue(base, local, remote, path, conflicts, pathParts);
    }
    function mergeValue(base, local, remote, path, conflicts, pathParts=[]){
        if(equal(local, remote)) return clone(local);
        if(equal(local, base)) return clone(remote);
        if(equal(remote, base)) return clone(local);
        if(local !== MISSING && remote !== MISSING && isObject(local) && isObject(remote)){
            return mergeObject(isObject(base) ? base : MISSING, local, remote, path, conflicts, pathParts);
        }
        if(local !== MISSING && remote !== MISSING && Array.isArray(local) && Array.isArray(remote)){
            return collectionField(pathParts)
                ? mergeArray(base, local, remote, path, conflicts, pathParts)
                : (conflict(conflicts, path, base, local, remote, 'field', pathParts), clone(local));
        }
        const kind = local === MISSING || remote === MISSING ? 'delete-vs-edit' : 'field';
        conflict(conflicts, path, base, local, remote, kind, pathParts);
        return clone(local);
    }
    function mergeEntities(baseItems, localItems, remoteItems, kind, path, conflicts, pathParts=[]){
        const baseMap = mapEntities(baseItems, kind);
        const localMap = mapEntities(localItems, kind);
        const remoteMap = mapEntities(remoteItems, kind);
        const order = [];
        const seen = new Set();
        [localMap, remoteMap, baseMap].forEach(map => map.forEach((_, key) => {
            if(!seen.has(key)){ seen.add(key); order.push(key); }
        }));
        const merged = [];
        order.forEach(key => {
            const baseItem = baseMap.get(key)?.item ?? MISSING;
            const localItem = localMap.get(key)?.item ?? MISSING;
            const remoteItem = remoteMap.get(key)?.item ?? MISSING;
            const itemPath = `${path}.${key}`;
            const value = mergeEntityValue(baseItem, localItem, remoteItem, itemPath, conflicts, [
                ...pathParts,
                {kind:'entity', entityKind:kind, id:key}
            ]);
            if(value === MISSING) return;
            const normalized = clone(value);
            if(kind === 'connection' && isObject(normalized) && !normalized.id) normalized.id = connectionId(normalized);
            merged.push(normalized);
        });
        return merged;
    }
    function assignDisplayNumbers(canvas){
        const nextCanvas = clone(canvas || {});
        const list = Array.isArray(nextCanvas.nodes) ? nextCanvas.nodes : [];
        const used = new Set();
        let next = positiveInteger(nextCanvas.nextNodeNumber, 1);
        list.forEach(node => {
            const current = positiveInteger(node?.displayNumber, 0);
            if(current && !used.has(current)){
                node.displayNumber = current;
                used.add(current);
                next = Math.max(next, current + 1);
                return;
            }
            while(used.has(next)) next += 1;
            node.displayNumber = next;
            used.add(next);
            next += 1;
        });
        nextCanvas.nextNodeNumber = next;
        return nextCanvas;
    }
    function allocateDisplayNumber(canvas){
        if(!canvas || typeof canvas !== 'object') return 1;
        const used = new Set((Array.isArray(canvas.nodes) ? canvas.nodes : [])
            .map(node => positiveInteger(node?.displayNumber, 0)).filter(Boolean));
        let next = positiveInteger(canvas.nextNodeNumber, 1);
        while(used.has(next)) next += 1;
        canvas.nextNodeNumber = next + 1;
        return next;
    }
    function merge(baseCanvas={}, localCanvas={}, remoteCanvas={}){
        const base = isObject(baseCanvas) ? baseCanvas : {};
        const local = isObject(localCanvas) ? localCanvas : {};
        const remote = isObject(remoteCanvas) ? remoteCanvas : {};
        const conflicts = [];
        const merged = {};
        const special = new Set(['nodes', 'connections', 'settings', 'viewport', 'revision', 'updated_at', 'nextNodeNumber', 'id']);
        const keys = new Set([...Object.keys(base), ...Object.keys(local), ...Object.keys(remote)]);
        keys.forEach(key => {
            if(special.has(key) || LOCAL_ONLY_KEYS.has(key)) return;
            const value = mergeValue(
                has(base, key) ? base[key] : MISSING,
                has(local, key) ? local[key] : MISSING,
                has(remote, key) ? remote[key] : MISSING,
                key,
                conflicts,
                [{kind:'property', key}]
            );
            if(value !== MISSING) merged[key] = value;
        });
        merged.id = remote.id || local.id || base.id;
        merged.nodes = mergeEntities(base.nodes, local.nodes, remote.nodes, 'node', 'nodes', conflicts, [{kind:'property', key:'nodes'}]);
        merged.connections = mergeEntities(base.connections, local.connections, remote.connections, 'connection', 'connections', conflicts, [{kind:'property', key:'connections'}]);
        const mergedNodeIds = new Set(merged.nodes.map(node => node?.id).filter(Boolean));
        merged.connections = merged.connections.filter(connection => (
            mergedNodeIds.has(connection?.from || connection?.source)
            && mergedNodeIds.has(connection?.to || connection?.target)
        ));
        merged.settings = mergeObject(
            isObject(base.settings) ? base.settings : {},
            isObject(local.settings) ? local.settings : {},
            isObject(remote.settings) ? remote.settings : {},
            'settings',
            conflicts,
            [{kind:'property', key:'settings'}]
        );
        // 视口、选中状态、光标和播放态属于当前标签页，远端不能把用户正在看的位置改走。
        if(has(local, 'viewport')) merged.viewport = clone(local.viewport);
        else if(has(base, 'viewport')) merged.viewport = clone(base.viewport);
        else if(has(remote, 'viewport')) merged.viewport = clone(remote.viewport);
        if(has(remote, 'revision')) merged.revision = remote.revision;
        else if(has(local, 'revision')) merged.revision = local.revision;
        if(has(remote, 'updated_at')) merged.updated_at = remote.updated_at;
        else if(has(local, 'updated_at')) merged.updated_at = local.updated_at;
        const counters = [base.nextNodeNumber, local.nextNodeNumber, remote.nextNodeNumber]
            .map(value => positiveInteger(value, 1));
        const maxNodeNumber = merged.nodes.reduce((max, node) => Math.max(max, positiveInteger(node?.displayNumber, 0)), 0);
        merged.nextNodeNumber = Math.max(...counters, maxNodeNumber + 1);
        const numbered = assignDisplayNumbers(merged);
        return {canvas:numbered, conflicts};
    }
    function pathText(pathParts=[]){
        return (Array.isArray(pathParts) ? pathParts : []).map(part => part?.kind === 'entity' ? String(part.id) : String(part?.key ?? '')).filter(Boolean).join('.');
    }
    function readPath(rootValue, pathParts=[]){
        let value = rootValue;
        for(const part of (Array.isArray(pathParts) ? pathParts : [])){
            if(part?.kind === 'entity'){
                if(!Array.isArray(value)) return MISSING;
                const found = mapEntities(value, part.entityKind || 'item').get(String(part.id));
                if(!found) return MISSING;
                value = found.item;
            } else {
                if(!isObject(value) || !has(value, part?.key)) return MISSING;
                value = value[part.key];
            }
        }
        return value === undefined ? MISSING : value;
    }
    function assignProperty(object, key, value){
        if(value === MISSING) delete object[key];
        else Object.defineProperty(object, key, {value:clone(value), enumerable:true, configurable:true, writable:true});
    }
    function writePathInPlace(rootCopy, pathParts, nextValue){
        const parts = Array.isArray(pathParts) ? pathParts : [];
        if(!parts.length) return false;
        function descend(parent, index){
            const part = parts[index];
            const terminal = index === parts.length - 1;
            if(part?.kind === 'entity'){
                if(!Array.isArray(parent)) return false;
                const identity = String(part.id);
                const found = mapEntities(parent, part.entityKind || 'item').get(identity);
                if(terminal){
                    if(nextValue === MISSING){
                        if(found) parent.splice(found.index, 1);
                    } else if(found){
                        parent[found.index] = clone(nextValue);
                    } else {
                        parent.push(clone(nextValue));
                    }
                    return true;
                }
                if(!found || !isObject(found.item)) return false;
                return descend(found.item, index + 1);
            }
            if(!isObject(parent) || typeof part?.key !== 'string') return false;
            if(terminal){
                assignProperty(parent, part.key, nextValue);
                return true;
            }
            if(!has(parent, part.key) || (!isObject(parent[part.key]) && !Array.isArray(parent[part.key]))) return false;
            return descend(parent[part.key], index + 1);
        }
        return descend(rootCopy, 0);
    }
    function partsPrefix(prefix, parts){
        return prefix.length <= parts.length && prefix.every((part, index) => equal(part, parts[index]));
    }
    function promoteMissingAncestor(pathParts, local, remote){
        const parts = Array.isArray(pathParts) ? pathParts : [];
        for(let index=0; index<parts.length; index += 1){
            if(index === parts.length - 1) continue;
            const prefix = parts.slice(0, index + 1);
            const localValue = readPath(local, prefix);
            const remoteValue = readPath(remote, prefix);
            if((localValue === MISSING) !== (remoteValue === MISSING)) return prefix;
            const nextPart=parts[index + 1];
            const canTraverse=(value)=>nextPart?.kind==='entity' ? Array.isArray(value) : isObject(value);
            if(!equal(localValue,remoteValue)&&(!canTraverse(localValue)||!canTraverse(remoteValue))) return prefix;
        }
        return parts;
    }
    function normalizedConflict(pathParts, base, local, remote, kind='field'){
        return {path:pathText(pathParts), pathParts:clone(pathParts), kind, base:clone(base), local:clone(local), remote:clone(remote)};
    }
    function mergeKeepingConflicts(baseCanvas={}, localCanvas={}, remoteCanvas={}, priorConflicts=[]){
        const merged = merge(baseCanvas, localCanvas, remoteCanvas);
        const all = new Map();
        merged.conflicts.forEach(item => {
            if(Array.isArray(item.pathParts)) all.set(JSON.stringify(item.pathParts), item);
        });
        (Array.isArray(priorConflicts) ? priorConflicts : []).forEach(item => {
            if(!Array.isArray(item?.pathParts)) return;
            const pathParts = promoteMissingAncestor(item.pathParts, localCanvas, remoteCanvas);
            const localValue = readPath(localCanvas, pathParts);
            const remoteValue = readPath(remoteCanvas, pathParts);
            if(equal(localValue, remoteValue)) return;
            const key = JSON.stringify(pathParts);
            if(!all.has(key)){
                const baseValue = readPath(baseCanvas, pathParts);
                all.set(key, normalizedConflict(pathParts, baseValue, localValue, remoteValue, item.kind || 'field'));
            }
        });
        let conflicts = [...all.values()];
        // A node/collection-entity existence conflict owns all of its descendants.
        conflicts = conflicts.filter((item, index) => !conflicts.some((other, otherIndex) => (
            otherIndex !== index && other.pathParts.length < item.pathParts.length
            && partsPrefix(other.pathParts, item.pathParts)
        )));
        const pendingCanvas=clone(merged.canvas);
        for(const item of conflicts){
            const localValue = readPath(localCanvas, item.pathParts);
            const remoteValue = readPath(remoteCanvas, item.pathParts);
            item.base = clone(readPath(baseCanvas, item.pathParts));
            item.local = clone(localValue);
            item.remote = clone(remoteValue);
            // Keep the latest local choice visible while waiting. The pending
            // path remains unresolved across polls until both values match or
            // the user explicitly chooses a side.
            writePathInPlace(pendingCanvas, item.pathParts, localValue);
        }
        return {...merged, canvas:pendingCanvas, conflicts};
    }
    function resolveConflicts(mergedCanvas={}, conflicts=[], choice='local', sources={}){
        if(!['local','remote'].includes(choice)) throw new TypeError('choice must be local or remote');
        let result = clone(mergedCanvas || {});
        const ordered = (Array.isArray(conflicts) ? conflicts : [])
            .filter(item => Array.isArray(item?.pathParts))
            .slice()
            .sort((left, right) => left.pathParts.length - right.pathParts.length);
        const selected = [];
        ordered.forEach(item => {
            if(selected.some(parts => partsPrefix(parts, item.pathParts))) return;
            selected.push(item.pathParts);
            writePathInPlace(result, item.pathParts, item[choice]);
            const parts = item.pathParts;
            if(parts.length === 2 && parts[0]?.kind === 'property' && parts[0].key === 'nodes'
                && parts[1]?.kind === 'entity' && parts[1].entityKind === 'node'){
                const nodeId = String(parts[1].id);
                const selectedNode = item[choice];
                const endpoint = connection => [connection?.from || connection?.source, connection?.to || connection?.target];
                const touchesNode = connection => endpoint(connection).includes(nodeId);
                const selectedSide = isObject(sources) ? sources[choice] : null;
                const selectedExists = selectedNode !== MISSING;
                const selectedSideNodes = mapEntities(selectedSide?.nodes, 'node');
                (Array.isArray(result.nodes) ? result.nodes : []).forEach(node => {
                    if(String(node?.id || '')===nodeId) return;
                    const referenceFields=['inputNodeIds'];
                    if(node?.type==='smart-group') referenceFields.push('items');
                    referenceFields.forEach(field=>{
                        const current=Array.isArray(node?.[field])?node[field]:null;
                        if(!current) return;
                        if(!selectedExists){
                            node[field]=current.filter(id=>String(id)!==nodeId);
                            return;
                        }
                        const sourceNode=selectedSideNodes.get(String(node.id))?.item;
                        if(Array.isArray(sourceNode?.[field])&&sourceNode[field].some(id=>String(id)===nodeId)){
                            node[field]=insertBySourceOrder(current,sourceNode[field],nodeId,id=>String(id));
                        }
                    });
                });
                let connections = Array.isArray(result.connections) ? result.connections.slice() : [];
                connections = connections.filter(connection => !touchesNode(connection));
                if(selectedNode !== MISSING){
                    const candidates = (Array.isArray(selectedSide?.connections) ? selectedSide.connections : []).filter(touchesNode);
                    candidates.forEach(connection => {
                        const [from, to] = endpoint(connection);
                        const nodeIds = new Set((Array.isArray(result.nodes) ? result.nodes : []).map(node => String(node?.id || '')));
                        if(!nodeIds.has(String(from || '')) || !nodeIds.has(String(to || ''))) return;
                        const id = connectionId(connection);
                        if(connections.some(existing=>connectionId(existing)===id)) return;
                        connections=insertBySourceOrder(
                            connections,selectedSide.connections,connection,connectionId
                        );
                    });
                }
                result.connections = connections;
            }
        });
        const nodeIds = new Set((Array.isArray(result.nodes) ? result.nodes : []).map(node => node?.id).filter(Boolean));
        result.connections = (Array.isArray(result.connections) ? result.connections : []).filter(connection => (
            nodeIds.has(connection?.from || connection?.source)
            && nodeIds.has(connection?.to || connection?.target)
        ));
        return result;
    }
    return {clone, equal, connectionId, merge, mergeKeepingConflicts, resolveConflicts, assignDisplayNumbers, allocateDisplayNumber};
});
