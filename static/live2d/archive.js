// Agent entry points. Run on the Studio origin with a browser File.
import {importAvatarFile, exportRigBundleZip, exportLayeredPsd} from '/static/vendor/avatar/rigArchive.js';

const endpoint = id => '/api/studio/live2d/' + encodeURIComponent(id);

async function request(url, options) {
    const response = await fetch(url, {cache:'no-store', ...options});
    const result = await response.json();
    if (!response.ok) {
        const detail = result.detail ?? result;
        throw new Error(detail.message ?? JSON.stringify(detail));
    }
    return result;
}

export async function importRig(id, expectedRevision, file) {
    const project = await request(endpoint(id));
    if (expectedRevision !== project.revision) throw new Error('请重新核对角色修订号');
    const model = await importAvatarFile(file);
    if (!model.parts.length || model.parts.length > 256) throw new Error('角色包需包含 1 至 256 个部件');
    const form = new FormData();
    const images = [model.sourceImageUrl, ...model.parts.map(part => part.imageUrl)];
    for (const [index, url] of images.entries()) {
        if (!url.startsWith('data:image/')) throw new Error('请使用包含图片的本地角色包');
        const image = await (await fetch(url)).blob();
        form.append('files',image,index ? 'layer-' + index + '.png' : 'source.png');
    }
    const {files} = await request('/api/local-assets/upload',{method:'POST',body:form});
    if (files.length !== images.length || files.some(file => !file.id)) throw new Error('角色图片入库不完整');
    const layers = model.parts.map(({imageUrl, ...part}, index) => ({...part, media_id:files[index + 1].id}));
    return request(endpoint(id), {
        method:'PUT',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({expected_revision:expectedRevision, source_id:files[0].id, layers,
            width:model.width, height:model.height, landmarks:model.landmarks || {}}),
    });
}

export async function exportRig(id, format) {
    const {name, live2d:rig} = await request(endpoint(id));
    if (!rig.layers.length) throw new Error('当前角色还没有部件');
    const model = {id, name, width:rig.width, height:rig.height, landmarks:rig.landmarks,
        sourceImageUrl:rig.source_url,
        parts:rig.layers.map(({url, media_id, ...layer}) => ({...layer, imageUrl:url}))};
    if (format === 'zip') return exportRigBundleZip(model);
    if (format === 'psd') return exportLayeredPsd(model);
    throw new Error('请选择 zip 或 psd');
}
