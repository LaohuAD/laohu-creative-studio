import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from model_capabilities import ModelCapabilityRegistry


@unittest.skipUnless(shutil.which("node"), "node is required for the front-end capability contract")
class LaohuNovemberFrontendTests(unittest.TestCase):
    def normalized_runninghub_upscale_profiles(self):
        registry = ModelCapabilityRegistry(ROOT)
        profiles = registry.runninghub_snapshot_profiles("global")
        image_ids = [
            model_id for model_id, profile in profiles.items()
            if profile.get("node_type") == "image_generation" and profile.get("operation") == "image_enhancement"
        ]
        video_ids = [
            model_id for model_id, profile in profiles.items()
            if profile.get("node_type") == "video_generation" and profile.get("operation") == "video_enhancement"
        ]
        catalog = registry.build_catalog([{
            "id": "runninghub",
            "name": "RunningHub",
            "rh_region": "global",
            "rh_regions": {
                "global": {
                    "enabled": True,
                    "image_models": image_ids,
                    "video_models": video_ids,
                }
            },
        }])
        return catalog["providers"][0]["models"]

    def run_capability_script(self, source):
        bootstrap = r"""
const fs=require('fs');
const vm=require('vm');
const context={module:{exports:{}},TextEncoder,console};
context.globalThis=context;
vm.runInNewContext(fs.readFileSync('./static/js/smart-model-capabilities.js','utf8'),context,{filename:'smart-model-capabilities.js'});
const c=context.module.exports;
"""
        result = subprocess.run(
            ["node", "-"],
            input=bootstrap + source,
            encoding="utf-8",
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(result.stdout)

    def test_string_parameters_and_prompt_inputs_obey_character_and_utf8_limits(self):
        result = self.run_capability_script(r"""
const draft={model_id:'seedance-2.5-standard-draft-to-video',node_type:'video_generation',operation:'draft_to_video',validation_mode:'strict',inputs:{},parameters:{draft_task_id:{type:'string',level:'required',min_chars:1,max_chars:80,source_field:'metadata.draft_task_id'}}};
const image={model_id:'seedream-v5.5-t2i',node_type:'image_generation',validation_mode:'strict',inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1,min_chars:5,max_chars:5000}},parameters:{safety_identifier:{type:'string',max_chars:4}}};
const qwen={model_id:'qwen-image-2.1-turbo',node_type:'image_generation',validation_mode:'strict',inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1,max_bytes:8192}},parameters:{watermark:{type:'boolean'},seed:{type:'integer',min:0,max:10}}};
console.log(JSON.stringify({
  missing:c.parameterIssues(draft,{}),
  whitespace:c.parameterIssues(draft,{draft_task_id:'   '}),
  validTask:c.parameterIssues(draft,{draft_task_id:'task-1'}),
  tooLong:c.parameterIssues(image,{safety_identifier:'12345'}),
  falseAndZero:c.parameterIssues(qwen,{watermark:false,seed:0}),
  tooShortPrompt:c.inputIssues(image,{prompt:'短句'}),
  utf8Over:c.inputIssues(qwen,{prompt:'茶'.repeat(2731)}),
  utf8AtLimit:c.inputIssues(qwen,{prompt:'茶'.repeat(2730)})
}));
""")
        self.assertIn("draft_task_id", result["missing"])
        self.assertIn("draft_task_id", result["whitespace"])
        self.assertEqual(result["validTask"], {})
        self.assertIn("safety_identifier", result["tooLong"])
        self.assertEqual(result["falseAndZero"], {})
        self.assertIn("prompt", result["tooShortPrompt"])
        self.assertIn("prompt", result["utf8Over"])
        self.assertEqual(result["utf8AtLimit"], {})

    def test_parameter_relations_and_conditional_reference_requirements(self):
        result = self.run_capability_script(r"""
const seedream={model_id:'seedream-v5.5-i2i',node_type:'image_generation',validation_mode:'strict',inputs:{reference:{media_type:'image',role:'reference',min:1,max:10}},parameters:{resolution:{type:'enum',options:['1k','2k']},width:{type:'integer',min:240,max:11520,requires_with:'height',paired_min_pixels:921600,paired_max_pixels:8294400,paired_max_aspect_ratio:16},height:{type:'integer',min:240,max:11520,requires_with:'width',paired_min_pixels:921600,paired_max_pixels:8294400,paired_max_aspect_ratio:16}}};
const qwen={model_id:'qwen-image-2.1-turbo',node_type:'image_generation',validation_mode:'strict',inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1},reference:{media_type:'image',role:'reference',min:0,max:4}},parameters:{resolution:{type:'enum',options:['1k','2k','720p'],default:'1k',options_require_input:{'720p':'reference'}}}};
console.log(JSON.stringify({
  missingPair:c.parameterIssues(seedream,{width:1024}),
  pairedTooLarge:c.parameterIssues(seedream,{width:11520,height:11520}),
  resolutionPrecedence:c.parameterIssues(seedream,{width:11520,height:11520,resolution:'2k'}),
  qwenNoReference:c.modelSupportsInputs(qwen,{text:1,image:0},{prompt:1},{resolution:'720p'}),
  qwenWithReference:c.modelSupportsInputs(qwen,{text:1,image:1},{prompt:1,reference:1},{resolution:'720p'}),
  qwen720pUnscoped:c.parameterIssues(qwen,{resolution:'720p'}),
  qwen720pScopedValid:c.parameterIssues(qwen,{resolution:'720p'},{text:1,image:1},{prompt:1,reference:1}),
  falseAndZero:c.parameterIssues({validation_mode:'strict',parameters:{enabled:{type:'boolean'},seed:{type:'integer',min:0,max:9}}},{enabled:false,seed:0})
}));
""")
        self.assertIn("height", result["missingPair"])
        self.assertIn("width", result["pairedTooLarge"])
        self.assertEqual(result["resolutionPrecedence"], {})
        self.assertFalse(result["qwenNoReference"])
        self.assertTrue(result["qwenWithReference"])
        self.assertEqual(result["qwen720pUnscoped"], {})
        self.assertEqual(result["qwen720pScopedValid"], {})
        self.assertEqual(result["falseAndZero"], {})

    def test_seedance_constraints_distinguish_draft_edit_and_extend(self):
        result = self.run_capability_script(r"""
const draft={model_id:'seedance-2.5-standard-t2v',node_type:'video_generation',operation:'text_to_video',validation_mode:'strict',inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1}},parameters:{draft:{type:'boolean'},resolution:{type:'enum',options:['480p','720p','1080p']}}};
const multi={model_id:'seedance-2.5-standard-multi',node_type:'video_generation',operation:'multimodal_to_video',validation_mode:'strict',inputs:{source_video:{media_type:'video',role:'source_video',min:0,max:10}},parameters:{duration:{type:'integer',options:[-1,5]},resolution:{type:'enum',options:['480p','720p']},aspect_ratio:{type:'enum',options:['adaptive','16:9']},omni_reference_task_type:{type:'enum',options:['reference','edit','extend','auto']}}};
const counts={video:1,text:1};
const roles={source_video:1,prompt:1};
const extend={omni_reference_task_type:'extend',duration:5,resolution:'720p',aspect_ratio:'adaptive'};
const edit={...extend,omni_reference_task_type:'edit',duration:-1};
console.log(JSON.stringify({
  badDraft:c.parameterIssues(draft,{draft:true,resolution:'1080p'}),
  goodDraft:c.parameterIssues(draft,{draft:true,resolution:'480p'}),
  editValid:c.parameterIssues(multi,edit,counts,roles),
  editNeedsMinusOne:c.parameterIssues(multi,{...edit,duration:5},counts,roles),
  editNeedsAdaptive:c.parameterIssues(multi,{...edit,aspect_ratio:'16:9'},counts,roles),
  extendValidWithoutMinusOne:c.parameterIssues(multi,extend,counts,roles),
  extendNeedsVideo:c.parameterIssues(multi,extend,{text:1},{prompt:1})
}));
""")
        self.assertIn("resolution", result["badDraft"])
        self.assertEqual(result["goodDraft"], {})
        self.assertEqual(result["editValid"], {})
        self.assertIn("duration", result["editNeedsMinusOne"])
        self.assertIn("aspect_ratio", result["editNeedsAdaptive"])
        self.assertEqual(result["extendValidWithoutMinusOne"], {})
        self.assertIn("source_video", result["extendNeedsVideo"])

    def test_promptless_draft_candidate_is_visible_only_for_empty_prompt_input(self):
        result = self.run_capability_script(r"""
const make=model_id=>({model_id,node_type:'video_generation',operation:'draft_to_video',validation_mode:'strict',readiness:'ready',runnable:true,selectable:true,inputs:{},parameters:{draft_task_id:{type:'string',level:'required',min_chars:1,source_field:'metadata.draft_task_id'}}});
const draft=make('seedance-2.5-standard-draft-to-video');
const globalDraft=make('seedance-2.5-global-standard-draft-to-video');
const ordinary={model_id:'seedance-2.5-standard-t2v',node_type:'video_generation',operation:'text_to_video',validation_mode:'strict',readiness:'ready',runnable:true,selectable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1}},parameters:{}};
const catalog={providers:[{id:'ai-money',models:[draft,globalDraft,ordinary]}]};
const empty=c.modelsForInputs(catalog,'video_generation',{text:1,__draft_prompt_present:false},{prompt:0});
const typed=c.modelsForInputs(catalog,'video_generation',{text:1,__draft_prompt_present:true},{prompt:1});
console.log(JSON.stringify({empty:empty.map(x=>x.model_id),typed:typed.map(x=>x.model_id)}));
""")
        self.assertIn("seedance-2.5-standard-draft-to-video", result["empty"])
        self.assertIn("seedance-2.5-global-standard-draft-to-video", result["empty"])
        self.assertIn("seedance-2.5-standard-t2v", result["empty"])
        self.assertIn("seedance-2.5-standard-t2v", result["typed"])
        self.assertNotIn("seedance-2.5-standard-draft-to-video", result["typed"])
        self.assertNotIn("seedance-2.5-global-standard-draft-to-video", result["typed"])
        self.assertIn("seedance-2.5-standard-t2v", result["typed"])

    def test_real_empty_prompt_modes_keep_exact_model_and_reference_requirements(self):
        result = self.run_capability_script(r"""
const models=JSON.parse(fs.readFileSync('./data/model_capabilities/providers/ai-money.json','utf8')).models;
const byId=id=>{const model=models.find(item=>item.model_id===id);return model?{...model,validation_mode:'strict'}:null;};
const domesticLayer=byId('seedream-v5.5-layer-decomposition');
const globalLayer=byId('dola-seedream-5.5-layer-decomposition');
const draft=byId('seedance-2.5-standard-draft-to-video');
const ordinary=byId('seedance-2.5-standard-t2v');
const canvasSource=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const match=canvasSource.match(/function smartRunNeedsPrompt\(sourceSettings=settings\)\{[\s\S]*?\n\}/);
if(!match) throw new Error('smartRunNeedsPrompt entry guard not found');
const canvasContext={
  settings:{},window:{SmartModelCapabilities:c},
  isApiLikeEngine:engine=>engine==='api',
  runningHubRunNeedsPrompt:()=>true,
  capabilityRegionForProvider:()=>'',
  capabilityProfileFor:()=>canvasContext.profile
};
vm.runInNewContext(`${match[0]}\nthis.check=smartRunNeedsPrompt;`,canvasContext);
const needsPrompt=(profile,apiKind)=>{
  canvasContext.profile=profile;
  return canvasContext.check({engine:'api',apiKind,videoProvider:'ai-money',videoModel:profile.model_id,provider_id:'ai-money',model:profile.model_id});
};
const catalog={providers:[{id:'ai-money',models:[domesticLayer,globalLayer,draft,ordinary]}]};
console.log(JSON.stringify({
  domesticLayerOptional:c.allowsEmptyPrompt(domesticLayer),
  globalLayerOptional:c.allowsEmptyPrompt(globalLayer),
  optionalPromptContract:c.allowsEmptyPrompt({...domesticLayer,operation:'text_to_image'}),
  layerNeedsPrompt:needsPrompt(domesticLayer,'image'),
  draftNeedsPrompt:needsPrompt(draft,'video'),
  ordinaryNeedsPrompt:needsPrompt(ordinary,'video'),
  layerWithRequiredReference:c.modelSupportsInputs(domesticLayer,{text:0,image:1},{reference:1},{}),
  layerWithoutReference:c.modelSupportsInputs(domesticLayer,{text:0,image:0},{},{}),
  layersVisibleWithReference:c.modelsForInputs(catalog,'image_generation',{text:1,image:1},{prompt:0,reference:1}).map(model=>model.model_id),
  layersHiddenWithoutReference:c.modelsForInputs(catalog,'image_generation',{text:1,image:0},{prompt:0}).map(model=>model.model_id)
}));
""")
        self.assertTrue(result["domesticLayerOptional"])
        self.assertTrue(result["globalLayerOptional"])
        self.assertTrue(result["optionalPromptContract"], "strict档案明确允许空文本时应按契约执行")
        self.assertFalse(result["layerNeedsPrompt"])
        self.assertFalse(result["draftNeedsPrompt"])
        self.assertTrue(result["ordinaryNeedsPrompt"])
        self.assertTrue(result["layerWithRequiredReference"])
        self.assertFalse(result["layerWithoutReference"])
        self.assertIn("seedream-v5.5-layer-decomposition", result["layersVisibleWithReference"])
        self.assertIn("dola-seedream-5.5-layer-decomposition", result["layersVisibleWithReference"])
        self.assertNotIn("seedream-v5.5-layer-decomposition", result["layersHiddenWithoutReference"])
        self.assertNotIn("dola-seedream-5.5-layer-decomposition", result["layersHiddenWithoutReference"])

    def test_upscale_candidates_follow_prompt_and_required_media_contracts(self):
        normalized_profiles = json.dumps(self.normalized_runninghub_upscale_profiles(), ensure_ascii=False)
        result = self.run_capability_script(r"""
const normalizedProfiles=__NORMALIZED_PROFILES__;
const models=JSON.parse(fs.readFileSync('./data/model_capabilities/providers/ai-money.json','utf8')).models;
const byId=id=>{const model=models.find(item=>item.model_id===id);return model?{...model,validation_mode:'strict'}:null;};
const image=byId('vosr2-image-upscale');
const video=byId('FlashVSR_video_upscale');
const imageWithoutPrompt={model_id:'rh-topaz-image-upscale',node_type:'image_generation',operation:'image_upscale',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{reference:{media_type:'image',role:'reference',min:1,max:1}},request_mapping:{prompt:'prompt',reference:'images'}};
const videoWithoutPrompt={model_id:'laohu-upscaler',node_type:'video_generation',operation:'video_upscale',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{source_video:{media_type:'video',role:'source_video',min:1,max:1}},request_mapping:{prompt:'prompt',source_video:'metadata.content'}};
const ordinaryVideo={model_id:'ordinary-t2v',node_type:'video_generation',operation:'text_to_video',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1}}};
const catalog={providers:[{id:'fixture',models:[image,imageWithoutPrompt,video,videoWithoutPrompt,ordinaryVideo].filter(Boolean)}]};
const imageBlank={text:0,image:1,__prompt_present:false};
const imageBlankRoles={prompt:0,reference:1};
const videoBlank={text:0,video:1,__prompt_present:false,__draft_prompt_present:false};
const videoBlankRoles={prompt:0,source_video:1};
const imageCandidates=c.modelsForInputs(catalog,'image_generation',imageBlank,imageBlankRoles).map(item=>item.model_id);
const videoMode=c.resolveVideoExecutionMode({videoCount:1});
const videoCandidates=c.modelsForInputs(catalog,'video_generation',videoBlank,videoBlankRoles,{__execution_mode:videoMode}).map(item=>item.model_id);
const ordinaryBlank=c.modelSupportsInputs(ordinaryVideo,{text:0,__prompt_present:false},{prompt:0},{});
const ordinaryTyped=c.modelSupportsInputs(ordinaryVideo,{text:1,__prompt_present:true},{prompt:1},{});
const noPromptWithText=c.modelSupportsInputs(videoWithoutPrompt,{text:1,video:1,__prompt_present:true},{prompt:1,source_video:1},{});
const noSource=c.modelSupportsInputs(videoWithoutPrompt,{text:0,video:0,__prompt_present:false},{prompt:0},{});
const emptyPromptModels={imageOptional:c.allowsEmptyPrompt(image),videoOptional:c.allowsEmptyPrompt(video),imageMediaOnly:c.allowsEmptyPrompt(imageWithoutPrompt),videoMediaOnly:c.allowsEmptyPrompt(videoWithoutPrompt)};
const rhImages=normalizedProfiles.filter(item=>item.node_type==='image_generation');
const rhVideos=normalizedProfiles.filter(item=>item.node_type==='video_generation');
const normalizedImageCandidates=c.modelsForInputs({providers:[{id:'runninghub',models:rhImages}]},'image_generation',{text:0,image:1,__prompt_present:false},{prompt:0,reference:1}).map(item=>item.model_id);
const normalizedVideoCandidates=c.modelsForInputs({providers:[{id:'runninghub',models:rhVideos}]},'video_generation',{text:0,video:1,__prompt_present:false},{prompt:0,source_video:1}).map(item=>item.model_id);
const normalizedTypedImageCandidates=c.modelsForInputs({providers:[{id:'runninghub',models:rhImages}]},'image_generation',{text:1,image:1,__prompt_present:true},{prompt:1,reference:1}).map(item=>item.model_id);
const normalizedUnready={...rhImages[0],readiness:'needs_profile'};
const ordinaryRunIssues=c.inputIssues(ordinaryVideo,{prompt:''});
console.log(JSON.stringify({imageCandidates,videoCandidates,videoMode,ordinaryBlank,ordinaryTyped,noPromptWithText,noSource,emptyPromptModels,normalizedImageCount:rhImages.length,normalizedVideoCount:rhVideos.length,normalizedImageCandidates,normalizedVideoCandidates,normalizedTypedImageCandidates,unreadyAllowsEmpty:c.allowsEmptyPrompt(normalizedUnready),ordinaryRunIssues}));
""".replace("__NORMALIZED_PROFILES__", normalized_profiles))
        self.assertIn("vosr2-image-upscale", result["imageCandidates"])
        self.assertIn("rh-topaz-image-upscale", result["imageCandidates"])
        self.assertIn("FlashVSR_video_upscale", result["videoCandidates"])
        self.assertIn("laohu-upscaler", result["videoCandidates"])
        self.assertEqual(result["videoMode"], "multimodal2video")
        self.assertTrue(result["ordinaryBlank"], "必填提示词模型在空白编辑器中仍应可先选择")
        self.assertTrue(result["ordinaryTyped"], "真实提示词仍应被计入普通视频候选")
        self.assertFalse(result["noPromptWithText"], "不接受提示词的精确profile不能吞掉用户文本")
        self.assertFalse(result["noSource"], "放大操作必须有档案要求的源媒体")
        self.assertTrue(all(result["emptyPromptModels"].values()))
        self.assertGreater(result["normalizedImageCount"], 0)
        self.assertGreater(result["normalizedVideoCount"], 0)
        self.assertEqual(len(result["normalizedImageCandidates"]), result["normalizedImageCount"])
        self.assertEqual(len(result["normalizedVideoCandidates"]), result["normalizedVideoCount"])
        self.assertEqual(result["normalizedTypedImageCandidates"], [], "无文本输入契约不能接收真实提示词")
        self.assertFalse(result["unreadyAllowsEmpty"], "未就绪档案不能开放空提示运行")
        self.assertIn("prompt", result["ordinaryRunIssues"], "普通必填提示词模型仍由运行时校验阻断空提示")

    def test_empty_prompt_run_guard_uses_strict_profile_input_metadata(self):
        result = self.run_capability_script(r"""
const source=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const guard=source.match(/function smartRunNeedsPrompt\(sourceSettings=settings\)\{[\s\S]*?\n\}/)?.[0];
if(!guard) throw new Error('smartRunNeedsPrompt helper not found');
const image={model_id:'rh-image-enhancement',node_type:'image_generation',operation:'image_enhancement',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{reference:{media_type:'image',role:'reference',min:1,max:1}}};
const video={model_id:'laohu-upscaler',node_type:'video_generation',operation:'video_upscale',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{source_video:{media_type:'video',role:'source_video',min:1,max:1}}};
const ordinary={model_id:'ordinary-t2i',node_type:'image_generation',operation:'text_to_image',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:1,max:1}}};
const layer={model_id:'seedream-v5.5-layer-decomposition',node_type:'image_generation',operation:'layer_decomposition',validation_mode:'strict',readiness:'ready',runnable:true,inputs:{prompt:{media_type:'text',role:'prompt',min:0,max:1},reference:{media_type:'image',role:'reference',min:1,max:10}}};
const profiles={image,video,ordinary,layer,unready:{...image,readiness:'needs_profile'}};
const guardContext={settings:{},window:{SmartModelCapabilities:c},isApiLikeEngine:engine=>engine==='api',runningHubRunNeedsPrompt:()=>true,capabilityRegionForProvider:()=>'',capabilityProfileFor:(provider,model,nodeType)=>profiles[model]};
vm.runInNewContext(`${guard}\nthis.check=smartRunNeedsPrompt;`,guardContext);
const check=(model,apiKind)=>guardContext.check({engine:'api',apiKind,provider_id:'test',model,videoProvider:'test',videoModel:model});
console.log(JSON.stringify({image:check('image','image'),video:check('video','video'),ordinary:check('ordinary','image'),layer:check('layer','image'),unready:check('unready','image')}));
""")
        self.assertFalse(result["image"], "图片放大以必需图像输入支持空提示")
        self.assertFalse(result["video"], "视频放大以必需视频输入支持空提示")
        self.assertTrue(result["ordinary"], "普通文生图仍要求提示词")
        self.assertFalse(result["layer"], "图层拆分保留精确档案中的可选提示词语义")
        self.assertTrue(result["unready"], "未就绪模型不能靠空提示绕过运行前要求")

    def test_canvas_picker_counts_actual_prompt_and_preserves_upscale_execution_mode(self):
        result = self.run_capability_script(r"""
const canvasSource=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const promptSource=canvasSource.match(/function capabilityPromptPresentForNode\(node=activeSettingsSubject\(\)\)\{[\s\S]*?\n\}/)?.[0];
const stateSource=canvasSource.match(/function executionSelectionInputState\(node, descriptor\)\{[\s\S]*?\n\}/)?.[0];
if(!promptSource||!stateSource) throw new Error('candidate input state functions not found');
const canvasContext={
  settings:{},
  SMART_NODE_TYPES:{textGenerator:'text',videoGenerator:'video',audioGenerator:'audio',musicGenerator:'music',imageGenerator:'image'},
  activeSettingsSubject:()=>null,
  activeComposerNode:()=>null,
  promptPlainText:()=>'',
  inputPromptTextFor:node=>String(node?.connectedPrompt||''),
  visibleReferenceImagesFor:node=>node?.refs||[],
  imageRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='image'),
  videoRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='video'),
  audioRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='audio'),
  textGenerationRequestForNode:()=>({inputRoles:{}}),
  textGenerationCandidateInputCounts:()=>({text:1}),
  smartSettingsForNode:()=>({}),
  capabilityInputRoles:(refs,promptPresent)=>{const roles={prompt:promptPresent?1:0};for(const ref of refs||[]){if(ref.kind==='image')roles.reference=(roles.reference||0)+1;if(ref.kind==='video')roles.source_video=(roles.source_video||0)+1;if(ref.kind==='audio')roles.reference_audio=(roles.reference_audio||0)+1;}return roles;},
  videoCapabilityInputRoles:(refs,source,promptPresent)=>canvasContext.capabilityInputRoles(refs,promptPresent)
};
vm.runInNewContext(`${promptSource}\n${stateSource}\nthis.state=executionSelectionInputState;`,canvasContext);
const imageBlank=canvasContext.state({id:'image-node',type:'image',promptDraftText:'',refs:[{url:'asset:image',kind:'image'}]},{kind:'image'});
const imageTyped=canvasContext.state({id:'image-node',type:'image',promptDraftText:'enhance detail',refs:[{url:'asset:image',kind:'image'}]},{kind:'image'});
const videoBlank=canvasContext.state({id:'video-node',type:'video',promptDraftText:'',refs:[{url:'asset:video',kind:'video'}]},{kind:'video'});
const videoTyped=canvasContext.state({id:'video-node',type:'video',promptDraftText:'enhance motion',refs:[{url:'asset:video',kind:'video'}]},{kind:'video'});
const videoMode=c.resolveVideoExecutionMode({videoCount:videoBlank.inputCounts.video});
console.log(JSON.stringify({imageBlank:imageBlank.inputCounts,imageBlankRoles:imageBlank.inputRoles,imageTyped:imageTyped.inputCounts,videoBlank:videoBlank.inputCounts,videoBlankRoles:videoBlank.inputRoles,videoTyped:videoTyped.inputCounts,videoMode}));
""")
        self.assertEqual(result["imageBlank"]["text"], 0)
        self.assertFalse(result["imageBlank"]["__prompt_present"])
        self.assertEqual(result["imageBlankRoles"]["prompt"], 0)
        self.assertEqual(result["imageTyped"]["text"], 1)
        self.assertTrue(result["imageTyped"]["__prompt_present"])
        self.assertEqual(result["videoBlank"]["text"], 0)
        self.assertFalse(result["videoBlank"]["__prompt_present"])
        self.assertFalse(result["videoBlank"]["__draft_prompt_present"])
        self.assertEqual(result["videoBlank"]["video"], 1)
        self.assertEqual(result["videoBlankRoles"]["source_video"], 1)
        self.assertEqual(result["videoTyped"]["text"], 1)
        self.assertTrue(result["videoTyped"]["__prompt_present"])
        self.assertEqual(result["videoMode"], "multimodal2video")

    def test_upscale_mode_labels_and_jimeng_toolbar_action_are_discoverable(self):
        normalized_profiles = json.dumps(self.normalized_runninghub_upscale_profiles(), ensure_ascii=False)
        result = self.run_capability_script(r"""
const normalizedProfiles=__NORMALIZED_PROFILES__;
const source=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const uiText=source.match(/function capabilityUiText\(zh, en\)\{[\s\S]*?\n\}/)?.[0];
const variantLabel=source.match(/function capabilityVariantLabel\(variant\)\{[\s\S]*?\n\}/)?.[0];
if(!uiText||!variantLabel) throw new Error('capability labels not found');
const labelContext={lang:'zh',window:{StudioI18n:{lang:()=>labelContext.lang}},capabilityUiText:(zh,en)=>labelContext.lang==='en'?en:zh,SUNO_ACTION_INFO:{}};
vm.runInNewContext(`${uiText}\n${variantLabel}\nthis.label=capabilityVariantLabel;`,labelContext);
const imageZh=labelContext.label({node_type:'image_generation',model_id:'vosr2-image-upscale',operation:'image_upscale',display_mode:'放大'});
const videoZh=labelContext.label({node_type:'video_generation',model_id:'FlashVSR_video_upscale',operation:'video_upscale',display_mode:'放大'});
const rhImage=labelContext.label(normalizedProfiles.find(item=>item.operation==='image_enhancement'));
const rhVideo=labelContext.label(normalizedProfiles.find(item=>item.operation==='video_enhancement'));
labelContext.lang='en';
const imageEn=labelContext.label({node_type:'image_generation',model_id:'vosr2-image-upscale',operation:'image_upscale',display_mode:'Upscale',variant_name_en:'Upscale'});
const videoEn=labelContext.label({node_type:'video_generation',model_id:'FlashVSR_video_upscale',operation:'video_upscale',display_mode:'Upscale',variant_name_en:'Upscale'});
const rhImageEn=labelContext.label(normalizedProfiles.find(item=>item.operation==='image_enhancement'));
const rhVideoEn=labelContext.label(normalizedProfiles.find(item=>item.operation==='video_enhancement'));
const topaz=normalizedProfiles.find(item=>item.operation==='image_enhancement'&&/topaz/i.test(item.model_id||''));
const topazEn=topaz?labelContext.label(topaz):'';
const i18n=fs.readFileSync('./static/js/i18n/smart-canvas.js','utf8');
const action=i18n.match(/"smart\.jimengUpscaleAction"\s*:\s*\{\s*zh:\s*"([^"]+)"\s*,\s*en:\s*"([^"]+)"/);
console.log(JSON.stringify({imageZh,videoZh,rhImage,rhVideo,imageEn,videoEn,rhImageEn,rhVideoEn,topazEn,action:action&&[action[1],action[2]],toolbarUsesAction:source.includes("label:tr('smart.jimengUpscaleAction')")}));
""".replace("__NORMALIZED_PROFILES__", normalized_profiles))
        self.assertIn("图片放大", result["imageZh"])
        self.assertIn("视频放大", result["videoZh"])
        self.assertIn("图片增强", result["rhImage"])
        self.assertIn("视频增强", result["rhVideo"])
        self.assertIn("Image upscaling", result["imageEn"])
        self.assertIn("Video upscaling", result["videoEn"])
        self.assertIn("image enhancement", result["rhImageEn"].lower())
        self.assertIn("video enhancement", result["rhVideoEn"].lower())
        self.assertNotIn("Image upscaling", result["rhImageEn"])
        self.assertNotIn("Video upscaling", result["rhVideoEn"])
        self.assertIn("image enhancement", result["topazEn"].lower())
        self.assertEqual(result["action"], ["即梦图片放大", "Jimeng image upscale"])
        self.assertTrue(result["toolbarUsesAction"])

    def test_jimeng_seedance_cli_ratio_respects_image_and_frame_modes(self):
        result = self.run_capability_script(r"""
const source=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const extract=name=>source.match(new RegExp(`function ${name}\\([^\\n]*\\)\\{[\\s\\S]*?\\n\\}`))?.[0];
const functions=['capabilityParameterDefaultValue','capabilityFixedChoices','capabilityParameterMemoryKey','capabilityParameterValues','capabilityParameterSubmissionValues','capabilityVideoParameterSubmissionValues','isJimengSeedanceCliProfile','seedance25AspectRatioFollowsFirstFrame','capabilityVideoParameterValues','videoExecutionModeFor'];
const bodies=functions.map(extract);
if(bodies.some(body=>!body)) throw new Error('video ratio helper not found');
const cli=JSON.parse(fs.readFileSync('./data/model_capabilities/providers/jimeng-cli.json','utf8')).models;
const profile=id=>({...cli.find(item=>item.model_id===id),validation_mode:'strict'});
const seedance20=profile('seedance2.0');
const seedance25=profile('seedance2.5');
const labelContext={
  CAPABILITY_PARAMETER_UNSET:'__canvas_unset__',
  smartCanvasPersonalizationStore:()=>({parameterOptionOrder:{}}),
  capabilityOptionOrderScope:()=>'fixture',
  recentSmartSettingsByMode:{},
  capabilityParameterIsOptional:spec=>['optional','advanced'].includes(String(spec?.level||'').toLowerCase()),
  capabilityParameterMustStayVisible:()=>false,
  capabilitySchemaDefaultIsValid:spec=>spec?.default!==undefined&&spec?.default!==null&&spec?.default!=='',
  imageRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='image'),
  videoRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='video'),
  audioRefsOnly:refs=>(refs||[]).filter(ref=>ref.kind==='audio'),
  videoShouldUseFrameRoles:(refs,settings)=>settings?.videoUseFrameRoles===true&&refs.filter(ref=>ref.kind==='image').length===2,
  window:{SmartModelCapabilities:c}
};
vm.runInNewContext(`${bodies.join('\n')}\nthis.params=capabilityVideoParameterValues;this.mode=videoExecutionModeFor;`,labelContext);
const images=[{url:'asset:image',kind:'image',width:1920,height:1080}];
const frames=[{url:'asset:first',kind:'image',width:1920,height:1080},{url:'asset:last',kind:'image',width:1920,height:1080}];
const legacy={videoAspect:'16:9',capabilityParameters:{}};
const defaultParams=labelContext.params(seedance25,legacy);
const explicitRatio={capabilityParameters:{'seedance2.0':{aspect_ratio:'9:16'},'seedance2.5':{aspect_ratio:'9:16'}}};
const staleRatio={capabilityParameters:{'seedance2.0':{aspect_ratio:'9:16'},'seedance2.5':{aspect_ratio:'not-supported'}}};
const mode20Image=labelContext.mode(seedance20,images,{...explicitRatio,videoUseFrameRoles:false});
const mode25Image=labelContext.mode(seedance25,images,{...staleRatio,videoUseFrameRoles:false});
const mode20Frames=labelContext.mode(seedance20,frames,{...explicitRatio,videoUseFrameRoles:true});
const mode25Frames=labelContext.mode(seedance25,frames,{...staleRatio,videoUseFrameRoles:true});
const suppressedFrameParams=labelContext.params(seedance25,staleRatio,mode25Frames);
const frameRequest=c.buildVideoRequest(seedance25,{prompt:'animate',provider_id:'jimeng-cli',model:'seedance2.5',images,videos:[],audios:[]},suppressedFrameParams);
frameRequest.parameters=c.effectiveParameters(seedance25,suppressedFrameParams);
const frameIssues=c.parameterIssues(seedance25,suppressedFrameParams);
const videoRun=source.slice(source.indexOf('async function runApiVideoGeneration('),source.indexOf('async function runApiAudioMediaGeneration('));
const videoRenderer=source.slice(source.indexOf('function renderApiVideoParams('),source.indexOf('function renderApiAudioParams('));
console.log(JSON.stringify({mode20Image,mode25Image,mode20Frames,mode25Frames,defaultParams,explicit20:labelContext.params(seedance20,explicitRatio,mode20Image),explicit25Frame:labelContext.params(seedance25,staleRatio,mode25Frames),explicit25Multimodal:labelContext.params(seedance25,explicitRatio,'multimodal2video'),frameRequest,frameIssues,videoRunUsesModeSpecificParameters:videoRun.indexOf('const executionMode = videoExecutionModeFor(profile, inputRefs, runSettings);') < videoRun.indexOf('const parameterValues = capabilityVideoParameterValues(profile, runSettings, executionMode);') && videoRun.includes('capabilityVideoParameterSubmissionValues(profile, runSettings, executionMode)') && videoRun.includes('payload.parameters = effectiveParameters'),videoUiFollowsFirstFrame:videoRenderer.includes('seedance25AspectRatioFollowsFirstFrame(profile, selectedExecutionMode)')&&videoRenderer.includes('delete parameters.aspect_ratio')&&videoRenderer.includes("'画幅跟随首帧','Frame aspect follows the first frame')")}));
""")
        self.assertEqual(result["mode20Image"], "image2video")
        self.assertEqual(result["mode25Image"], "image2video")
        self.assertEqual(result["mode20Frames"], "frames2video")
        self.assertEqual(result["mode25Frames"], "frames2video")
        self.assertEqual(result["defaultParams"].get("aspect_ratio"), "1:1",
                         "initial ratio is the first exposed choice, independent of the old videoAspect value")
        self.assertEqual(result["explicit20"].get("aspect_ratio"), "9:16")
        self.assertNotIn("aspect_ratio", result["explicit25Frame"], "Seedance 2.5 image/frame modes follow the first frame")
        self.assertEqual(result["explicit25Multimodal"].get("aspect_ratio"), "9:16")
        self.assertNotIn("aspect_ratio", result["frameRequest"], "the CLI request must omit top-level frame mode aspect_ratio")
        self.assertNotIn("aspect_ratio", result["frameRequest"]["parameters"])
        self.assertEqual(result["frameIssues"], {}, "an inapplicable saved value cannot block this mode")
        self.assertTrue(result["videoRunUsesModeSpecificParameters"])
        self.assertTrue(result["videoUiFollowsFirstFrame"])

    def test_video_picker_uses_only_execution_mode_and_keeps_promptless_upscale_available(self):
        normalized_profiles = json.dumps(self.normalized_runninghub_upscale_profiles(), ensure_ascii=False)
        result = self.run_capability_script(r"""
const normalizedProfiles=__NORMALIZED_PROFILES__;
const source=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const extract=name=>source.match(new RegExp(`function ${name}\\([^\\n]*\\)\\{[\\s\\S]*?\\n\\}`))?.[0];
const names=['capabilityParameterDefaultValue','capabilityFixedChoices','capabilityParameterMemoryKey','capabilityParameterValues','capabilityParameterSubmissionValues','capabilityVideoParameterSubmissionValues','isJimengSeedanceCliProfile','seedance25AspectRatioFollowsFirstFrame','capabilityVideoParameterValues','videoExecutionModeFor','capabilityVideoPickerParameterIntent','renderApiVideoParams','ensureExecutionSelectionDefaults'];
const bodies=names.map(extract);
if(bodies.some(body=>!body)) throw new Error('picker execution helper not found');
const cli=JSON.parse(fs.readFileSync('./data/model_capabilities/providers/jimeng-cli.json','utf8')).models;
const profile={...cli.find(item=>item.model_id==='seedance2.0'),provider_id:'jimeng-cli',node_type:'video_generation',validation_mode:'strict',readiness:'ready',runnable:true};
const promptless=normalizedProfiles.find(item=>item.operation==='video_enhancement'&&!Object.keys(item.parameters||{}).length&&item.inputs?.source_video?.min===1);
if(!promptless) throw new Error('no normalized promptless video enhancement profile');
const target={engine:'api',videoProvider:'jimeng-cli',videoModel:'seedance2.0',videoFamilyId:profile.family_id,videoUseFrameRoles:false,capabilityParameters:{'seedance2.0':{duration:10,aspect_ratio:'9:16',resolution:'720p'}}};
const node={};
const descriptor={kind:'video',nodeType:'video_generation',providerKey:'videoProvider',modelKey:'videoModel',familyKey:'videoFamilyId'};
const refs=[{url:'asset:video',kind:'video'}];
const captured={};
const inputCounts={text:0,image:0,video:1,audio:0,__prompt_present:false,__draft_prompt_present:false};
const canvasContext={
  settings:target,node,descriptor,refs,captured,promptless,
  CAPABILITY_PARAMETER_UNSET:'__canvas_unset__',
  smartCanvasPersonalizationStore:()=>({parameterOptionOrder:{}}),
  capabilityOptionOrderScope:()=>'fixture',
  recentSmartSettingsByMode:{},
  capabilityParameterIsOptional:spec=>['optional','advanced'].includes(String(spec?.level||'').toLowerCase()),
  capabilityParameterMustStayVisible:()=>false,
  capabilitySchemaDefaultIsValid:spec=>spec?.default!==undefined&&spec?.default!==null&&spec?.default!=='',
  capabilityRegionForProvider:()=>'',
  capabilityProfileFor:(provider,model)=>provider==='jimeng-cli'&&model==='seedance2.0'?profile:null,
  imageRefsOnly:items=>(items||[]).filter(item=>item.kind==='image'),
  videoRefsOnly:items=>(items||[]).filter(item=>item.kind==='video'),
  audioRefsOnly:items=>(items||[]).filter(item=>item.kind==='audio'),
  window:{SmartModelCapabilities:c},
  activeSettingsSubject:()=>node,
  capabilityInputCounts:()=>({...inputCounts}),
  visibleReferenceImagesFor:()=>refs,
  capabilityPromptPresentForNode:()=>false,
  executionSelectionDescriptor:()=>descriptor,
  capabilityPickerDraft:()=>({provider:target.videoProvider,model:target.videoModel,familyId:target.videoFamilyId,region:''}),
  videoCapabilityInputRoles:()=>({source_video:1}),
  manualSmartVideoLink:()=>false,
  resolveCapabilityFamilyPickerSelection:(...args)=>{captured.renderIntent=args[6];return {profile,family:{family_id:profile.family_id},variantGroups:[]};},
  applyCapabilityPickerSelection:()=>{},
  renderCapabilityParameters:parameterProfile=>{captured.renderParameters=parameterProfile.parameters||{};return {markup:'',settingsControl:null};},
  renderCapabilityModelPicker:()=>'',capabilityFamilySelectionNote:()=>'',capabilityVariantSelectionNote:()=>'',
  renderVideoInputModeControl:()=>'',capabilityStatusNote:()=>'',capabilityUiText:zh=>zh,
  renderExecutionConfigPanel:markup=>markup,escapeHtml:value=>String(value),dynamicParams:{innerHTML:''},
  executionSelectionInputState:()=>({inputCounts:{...inputCounts},inputRoles:{source_video:1}}),
  executionCompatibleProviderIds:(...args)=>{captured.ensureCandidateIntent=args[3];return ['jimeng-cli'];},
  isCanvasSettingsMode:false,
  resolveCapabilityFamilySelection:(...args)=>{captured.ensureResolvedIntent=args[7];return {profile,family:{family_id:profile.family_id},invalidSelection:false,invalidVariant:false};}
};
vm.runInNewContext(`${bodies.join('\n')}\nthis.render=renderApiVideoParams;this.ensure=ensureExecutionSelectionDefaults;`,canvasContext);
canvasContext.render();
canvasContext.ensure(target,node,{resetSelection:false});
const candidateCounts={text:0,video:1,__prompt_present:false};
const candidateSelectable=c.modelSupportsInputs(promptless,candidateCounts,{source_video:1},captured.renderIntent);
console.log(JSON.stringify({
  renderIntent:captured.renderIntent,
  ensureCandidateIntent:captured.ensureCandidateIntent,
  ensureResolvedIntent:captured.ensureResolvedIntent,
  storedParamsPreserved:target.capabilityParameters['seedance2.0'].duration===10&&target.capabilityParameters['seedance2.0'].aspect_ratio==='9:16'&&target.capabilityParameters['seedance2.0'].resolution==='720p',
  candidateSelectable
}));
""".replace("__NORMALIZED_PROFILES__", normalized_profiles))
        expected_intent = {"__execution_mode": "multimodal2video"}
        self.assertEqual(result["renderIntent"], expected_intent)
        self.assertEqual(result["ensureCandidateIntent"], expected_intent)
        self.assertEqual(result["ensureResolvedIntent"], expected_intent)
        self.assertTrue(result["storedParamsPreserved"])
        self.assertTrue(result["candidateSelectable"], "a connected source video with a blank prompt can select a strict promptless enhancer")

    def test_new_parameter_names_and_video_task_labels_preserve_request_values(self):
        result = self.run_capability_script(r"""
const source=fs.readFileSync('./static/js/smart-canvas.js','utf8');
const parameterSource=source.match(/function capabilityParameterLabel\([^\n]*\)\{[\s\S]*?\n\}/)?.[0];
const optionSource=source.match(/function capabilityOptionLabel\([^\n]*\)\{[\s\S]*?\n\}/)?.[0];
if(!parameterSource||!optionSource) throw new Error('capability label functions not found');
const labelContext={
  lang:'zh',
  window:{StudioI18n:{lang:()=>labelContext.lang}},
  capabilityUiText:(zh,en)=>labelContext.lang==='en'?en:zh,
  generatedCapabilityParameterLabel:()=> 'fallback',
  tr:()=>''
};
vm.runInNewContext(`${parameterSource}\n${optionSource}\nthis.parameterLabel=capabilityParameterLabel;this.optionLabel=capabilityOptionLabel;`,labelContext);
const fields=['draft','omni_reference_task_type','max_images','text_recognition','safety_identifier'];
const parameters=Object.fromEntries(fields.map(key=>[key,labelContext.parameterLabel(key,{},{} )]));
const optionValues=['reference','edit','extend','auto'];
const chineseOptions=Object.fromEntries(optionValues.map(value=>[value,labelContext.optionLabel('omni_reference_task_type',value)]));
labelContext.lang='en';
const englishParameters=Object.fromEntries(fields.map(key=>[key,labelContext.parameterLabel(key,{},{} )]));
const englishOptions=Object.fromEntries(optionValues.map(value=>[value,labelContext.optionLabel('omni_reference_task_type',value)]));
const raw={omni_reference_task_type:'extend'};
const profile={validation_mode:'strict',parameters:{omni_reference_task_type:{type:'enum',options:optionValues}}};
console.log(JSON.stringify({parameters,englishParameters,chineseOptions,englishOptions,submitted:c.effectiveParameters(profile,raw),raw}));
""")
        self.assertEqual(result["parameters"], {
            "draft": "生成480p样片",
            "omni_reference_task_type": "视频任务类型",
            "max_images": "最多输出图片数（含底图）",
            "text_recognition": "文字识别",
            "safety_identifier": "安全标识",
        })
        self.assertEqual(result["englishParameters"], {
            "draft": "Generate 480p draft",
            "omni_reference_task_type": "Video task type",
            "max_images": "Maximum output images (including base)",
            "text_recognition": "Text recognition",
            "safety_identifier": "Safety identifier",
        })
        self.assertEqual(result["chineseOptions"], {
            "reference": "参考生成", "edit": "编辑", "extend": "延长", "auto": "自动"
        })
        self.assertEqual(result["englishOptions"], {
            "reference": "Reference generation", "edit": "Edit", "extend": "Extend", "auto": "Auto"
        })
        self.assertEqual(result["submitted"]["omni_reference_task_type"], "extend")
        self.assertEqual(result["raw"]["omni_reference_task_type"], "extend")


if __name__ == "__main__":
    unittest.main()
