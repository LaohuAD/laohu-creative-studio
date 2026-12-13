"""根据项目真实身份生成接入说明；创作技能准备与作品执行互相独立。"""
import json
import logging

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from starlette.concurrency import run_in_threadpool
from studio_modules import (
    CONNECTION_MODULE_IDS, PREPARATION_MODULE_IDS, STUDIO_CAPABILITY_LABELS,
    studio_module_identity,
)
from studio_projects import StudioProjectStore, _raise_store_error

AGENT_OPERATION_MAX_ATTEMPTS = 3
AGENT_OPERATION_RETRY_BACKOFF_SECONDS = (2, 5)
AGENT_OPERATION_RETRY_WAIT_BUDGET_SECONDS = 60
LOGGER = logging.getLogger(__name__)


def agent_error_recovery_contract(module: str, project_id: str, lang: str) -> str:
    """项目接入文档中的生成任务恢复规则。"""
    english = lang.startswith('en')
    identity = studio_module_identity(module)
    module_label = identity.label_en if english else identity.label_zh
    graph_id = identity.settings_canvas_id
    max_retries = AGENT_OPERATION_MAX_ATTEMPTS - 1
    first_delay, second_delay = AGENT_OPERATION_RETRY_BACKOFF_SECONDS
    wait_budget = AGENT_OPERATION_RETRY_WAIT_BUDGET_SECONDS

    if english:
        return (f'\n## Error recovery and reporting\n\nThis contract is for {module_label} (`module={module}`, `project_id={project_id}`, module settings graph `{graph_id}`). '
                f'Use one shared Agent-wide retry budget per logical generation request across its initial attempt and all prior recovery attempts, capped at {AGENT_OPERATION_MAX_ATTEMPTS} total; never multiply it across layers or reset it when creating a new operation ID. The user-authorized generation request permits retries within this budget, so do not ask after each attempt. Automatically continue after the first two recoverable failures. Connection, preflight, submit-acceptance recovery, original-task polling, and managed-result collection/association recovery use this same budget; collection/association never reruns the supplier. '
                f'Use {first_delay} seconds before the second attempt and {second_delay} seconds before the third. Honor a valid `Retry-After` value instead of retrying early; keep total automatic waiting within {wait_budget} seconds. '
                'If Retry-After exceeds the remaining wait budget, stop automatic retries, report the required wait and actual attempts made, and ask the user how to proceed; do not retry early, wait indefinitely, cancel an already-running task, or claim unused attempts.\n\n'
                'Before retrying a request, distinguish transient network/timeouts, temporary 5xx/429, deterministic errors, and task state. Permission, balance, Schema, missing-input, revision, or configuration failures require checking the running OpenAPI, actual project/configuration and safe error details; do not blindly retry or change keys, platform, model, prompts, parameters, inputs, or project data. If it cannot be safely corrected within the original request snapshot, stop and report the block.\n\n'
                'When a `task_id`, `run_id`, or `task_ids` is known, query that original task. Successful queued/running status is normal polling and does not count as failure; failed status-query calls consume this budget but do not prove terminal failure. Query errors do not authorize a new task. If acceptance is uncertain, use the same `request_id`/`client_operation_id` and exact payload only when the endpoint guarantees idempotency; otherwise query/check only. Never infer that an operation was not accepted. `cancelled` and user cancellation are not retryable failures. Stop immediately on user stop.\n\n'
                'When an explicitly authorized generation task is confirmed terminal `failed` (not `cancelled`), automatically submit a fresh-ID retry within the same remaining budget. Retain and reuse the original authorized request values, never the current draft; a new ID does not reset or expand the budget. Compare only identity fields applicable and available under the module’s actual contract (project/source revision or digest, source node/model/platform/mode, parameters/inputs, configuration fingerprint, where exposed); do not require absent fields or invent an API for private snapshots. Stop and report only if the original request cannot be retained/identified or available applicable evidence shows a change/conflict. Preserve the original failed task and all results. A successful generation whose managed result only failed collection/association must be queried/recovered as that same task, never resubmitted.\n\n'
                'Successful completion of the logical operation ends recovery. A successful poll of a still-running task is not completion. If the third total attempt also fails, stop without a fourth. Report actual count, module/project/node, platform, exact model ID/mode, phase, each attempt’s safe error code and sanitized reason, original and retry task/operation IDs with acceptance status, checks, and a concrete next step. Separate facts from inference; never include keys, tokens, credentials, full prompts, request bodies, or private payloads. The user authorized retries only within this budget; ask for a new decision after exhaustion, not between attempts. Connection, listing, and reading never generate.\n')
    return (f'\n## 错误恢复与报告\n\n本契约适用于{module_label}（module={module}，project_id={project_id}，模块配置图 ID={graph_id}）。'
            f'同一用户已明确提交的生成请求授权在同一逻辑预算内重试，最多 {AGENT_OPERATION_MAX_ATTEMPTS} 次（首次请求加最多 {max_retries} 次自动重试；已用尝试计入）。前两次可恢复失败自动继续，不逐次询问；换新 operation ID 不重置预算。第二次前等待 {first_delay} 秒，第三次前等待 {second_delay} 秒。'
            f'有有效 Retry-After 时按其时间等待，不提前重试；自动等待总计不超过 {wait_budget} 秒。若 Retry-After 超过剩余等待预算，停止自动重试，报告需要等待的时间及实际尝试次数，并询问用户下一步；不提前重试、不无限等待、不取消仍运行的任务，也不把未执行的次数报满。\n\n'
            '重试前区分短暂网络/超时、临时 5xx/429、任务终态与确定性错误。权限、余额、Schema、缺少输入、作品 revision 或配置冲突，先读取运行服务 OpenAPI、真实配置、精确模型/工作流 Schema、节点输入及安全错误；不盲目重试，不改密钥、平台、模型、提示词、参数、输入或项目数据。无法在原授权快照内安全修正时停止并报告。\n\n'
            '唯一预算覆盖模型接入与配置读取、无副作用预检、提交受理恢复、原任务轮询、受管结果收集/关联；新 operation ID 仍占用剩余预算，不能重置或按SDK/层叠加。已知 task_id/run_id/task_ids 先查原任务。成功查询返回 queued/running 是正常轮询，不计失败；状态查询网络/超时/临时HTTP失败计入预算，但不能据此判定终态失败或新交任务。未知回执仅在真实接口保证幂等时用原 ID/载荷恢复，否则只查询核验。cancelled 或用户取消不自动重试。收集/关联失败只恢复原任务，不重跑供应商。\n\n'
            '显式授权生成的真实任务确认终态 failed（不含 cancelled）后，必须在同一剩余预算内自动用新 operation ID 重试，不逐次询问；保留并复用原请求值，不用当前草稿，新 ID 不重置预算。只核对模块契约实际提供且适用的请求身份字段；不要求缺失字段，也不臆造私有快照接口。若无法保留/识别原请求，或可用字段显示变化/冲突，才停止并报告。旧任务和结果保留。\n\n'
            '本次逻辑操作成功即结束恢复；单次查询成功但任务仍在运行时，继续查询原任务。可恢复错误在第三次仍失败时停止、不自动进入第 4 次；报告实际次数、模块/项目/节点、平台/精确模型/模式、阶段、各次安全错误与脱敏原因、原和新 task/operation ID 及受理状态、已检查项与下一步，明确事实/推断且不含密钥或私有载荷。预算耗尽后请用户决定是否继续；取消即停。连接/查看/读取不生成。\n')


def agent_canvas_write_protection_contract(
    module: str, project_id: str, base: str, lang: str,
) -> str:
    """Describe saved-state checks and the exact canvas graph CAS field."""
    english = lang.startswith('en')
    identity = studio_module_identity(module)
    graph_id = project_id if module == 'canvas' else identity.settings_canvas_id
    capabilities_url = f'{base}/api/agent/capabilities'
    node_index = f'{base}/api/agent/canvases/{graph_id}/nodes'
    node_context = f'{node_index}/{{node_id}}'

    if english:
        return (f'\n## Protecting saved canvas edits\n\nFirst read GET {capabilities_url}; use this guard as enforced only when `content_write_guard.server_enforced` is true. If the field is absent, do not claim protected writes or proceed with writes that require this concurrency protection. Before a content write, read the current target and compare each affected field with the saved baseline originally used for the proposed change. Pair a revision with the exact snapshot used to derive its payload; for multiple targets, compare them against one snapshot, never attach a newer revision to stale content. Read the revision from the canvas you will change, including the destination canvas for a script import. A source settings graph has its own revision. The node index and detail routes ({node_index} and {node_context}) expose the current `canvas_revision`. Every new graph content write (`create_node`, `update_node`, `delete_node`, `connect`, `disconnect`, `arrange`, `duplicate_node`, `group_nodes`) must send it as `args.expected_canvas_revision`. This is a canvas-level compare-and-swap, distinct from `update_node.args.expected_revision`, which checks the node’s `creationRevision`. The server checks, mutates, and saves under one lock. The executor reports a stale guard as conflict status 409 without saving or notifying; the `/commands` POST commonly returns an HTTP 200 queued/running command receipt, so query the original command and inspect terminal `failed`, `error_status:409`, and detail code `CANVAS_REVISION_CONFLICT`. POST acceptance is not a successful write. An exact same `request_id` and payload replays its committed result before checking the now-stale guard. A safely re-derived changed payload after a confirmed conflict uses a new `request_id`; reuse an old ID only for that exact payload, and query the original command for uncertain acceptance. Older calls may omit the guard for compatibility, so do not claim legacy unguarded writes are protected.\n\nA 409 means stop and reread, not blindly raise the revision and retry. Compare the current target to the original baseline and proposed patch: unrelated field/node changes may be merged safely against the newly read canvas and its latest revision. If the same field or connection changed, a target was deleted, a grouping/position change would overwrite current state, or impact cannot be determined, stop the affected write and preserve the current saved state. In the Agent conversation, report the stable node ID/number, actual current value and proposed change, plus the consequence of overwriting or recreating it; ask the user what to do. Do not infer who made an external change. A user’s edit or deletion takes precedence by default, and a deleted node must not be recreated automatically. A user decision authorizes only the specified object/fields; reread them again before applying it.\n\nCanvas APIs expose saved state only and cannot see unsaved browser drafts; never claim those drafts were checked. This guard applies to shared canvas/configuration-graph writes only. Article, music, script, novel, and other project objects keep their own real OpenAPI `expected_revision`, source digest, or field-specific concurrency contract; do not substitute `canvas_revision` for those values.\n')
    return (f'\n## 保护已保存的画布修改\n\n先读取 GET {capabilities_url}；仅当 `content_write_guard.server_enforced` 为 true 时才把 guard 视为服务端已执行。若字段不存在，不得声称写入受保护，也不要继续依赖该保护的写操作。写入内容前，先读取当前目标，并把每个待改字段与提出变更时读取的已保存基线比较。revision 必须配对生成拟写载荷时读取的同一快照；涉及多个目标时按同一快照逐项核对，不能把新 revision 贴到旧载荷上。写入哪张画布就读哪张画布的修订号。剧本导入读取目标画布的修订号，模型配置图有自己的修订号。节点目录和详情（GET {node_index}、GET {node_context}）公开当前 `canvas_revision`。新图内容写入（`create_node`、`update_node`、`delete_node`、`connect`、`disconnect`、`arrange`、`duplicate_node`、`group_nodes`）必须在 `args.expected_canvas_revision` 携带该值。这是画布级比较并交换，与 `update_node.args.expected_revision` 不同；后者检查节点的 `creationRevision`。服务端在同一把锁内完成检查、修改和保存。执行器以冲突状态 409 报告过期 guard，不保存也不发通知；`/commands` 的 POST 通常返回 HTTP 200 的 queued/running 命令回执，须查询原命令，检查终态 `failed`、`error_status:409` 与详情码 `CANVAS_REVISION_CONFLICT`。POST 已受理不等于写入成功。相同 `request_id` 与相同载荷会先恢复已提交结果，再检查可能已过期的 guard。确认冲突后安全重算出的不同载荷要用新的 `request_id`；旧 ID 只用于原载荷恢复，回执不确定时先查询原命令。兼容旧调用可省略 guard，因此不得声称旧的无 guard 写入已受保护。\n\n409 表示停止并重读，不能盲目提高 revision 后重试。对比当前目标、最初基线与拟提交内容：无关字段或节点变化可以基于最新画布与最新 revision 安全合并。同字段或连线已变、目标已删除、分组/位置会覆盖现状，或影响无法判断时，停止受影响的写入并保留当前已保存状态。在 Agent 对话中说明稳定节点 ID/编号、实际当前值、拟变更，以及覆盖或重建的后果，再询问用户如何处理。没有证据时不要推断外部改动由谁造成。默认保护用户编辑与删除，不自动补回已删节点。用户决定只授权明确指定的对象和字段；提交前再次读取核对。\n\n画布 API 只能读取已保存状态，看不到浏览器尚未提交的草稿，不得声称已检查这类草稿。该 guard 只适用于共享画布/配置图内容写入；文章、音乐、剧本、小说及其他作品对象继续使用各自 OpenAPI 规定的真实 `expected_revision`、来源摘要或字段级并发契约，不能用 `canvas_revision` 替代。\n')


def module_calling_guide(module: str, base: str, lang: str = 'zh') -> str:
    """模块配置调用说明不依赖作品对象；读取本说明不创建项目、节点或任务。"""
    identity = studio_module_identity(module)
    graph_id = identity.settings_canvas_id
    source = f'{base}/api/agent/canvases/{graph_id}/nodes'
    if lang.startswith('en'):
        return (f'# Calling configured models · {identity.label_en}\n\n'
                'Model invocation, project management, and generated-result management are separate. '
                'The user may borrow this module’s configured model without opening or connecting a project. '
                'Do not create a project, canvas, work record, or output node just to make a call. '
                'Only an explicitly requested canvas operation turns generated content into work nodes. Editing a model-configuration graph is separate settings maintenance, never triggered by a simple call.\n\n'
                f'Read GET {base}/api/canvases/{graph_id}; consult GET {base}/openapi.json for unfamiliar contracts. '
                f'Configuration source: {graph_id}; list GET {source}, then GET {source}/{{node_id}}. '
                'Follow the requested purpose output to its connected execution node unless the user explicitly names a source. Keep the site, selected credential class, defaults, system prompt, and locked references. '
                'One-off task inputs do not rewrite shared configuration. Use the existing adapter in OpenAPI for the actual node type, not an invented universal generation endpoint.\n\n'
                'For a saved RunningHub AI application: validate the exact fields with POST /api/canvas-preflight '
                '(provider_id:runninghub, node_type:ai_application, ai_app_id, region, app_field_values). '
                'Upload local media through POST /api/runninghub/upload-asset with region and apiVersion:v2. '
                'Submit POST /api/runninghub/submit with webappId, nodeInfoList, region, useWallet, apiVersion:v2. '
                'Poll GET /api/runninghub/query using the returned taskId and the same site, credential choice, and apiVersion. '
                'Generation uses saved validated fields; refreshing application display metadata is not mandatory for each call. '
                'Do not read provider keys, switch sites, or resubmit under another protocol after an uncertain receipt.\n\n'
                'Managed media results are returned as /api/results/{id} and belong to the shared result library. '
                'Standalone text can be registered through POST /api/canvas-text-results without canvas_id. '
                'These legacy canvas-prefixed result endpoints do not create a canvas or project when no canvas association is supplied. '
                'Return playable/viewable results. Connecting a project does not expand write authorization. '
                'Write or associate a work only when the current request means to update that work and its real API supports the result format. '
                'An audio result is not article Markdown/HTML, and unsupported formats are never forced into project fields.\n')
    return (f'# 调用已配置模型 · {identity.label_zh}\n\n'
            '模型调用、项目管理、生成结果管理分别处理。用户只指定本模块 API 设置中的模型时，无需先接入或创建项目。'
            '不为一次调用新建项目、画布、作品记录或输出节点；只有明确的画布创作请求才将生成内容做成作品节点。模型配置图的编辑属于独立设置维护，不由普通调用触发。\n\n'
            f'读 GET {base}/api/canvases/{graph_id}。遇到不熟悉的接口再查 GET {base}/openapi.json。'
            f'配置来源是 {graph_id}；用 GET {source} 定位稳定节点，再读 GET {source}/{{node_id}}。'
            '用户未点名来源时，沿对应用途输出端口的输入连线定位执行节点；端口缺失或未连接时提示配置。保留站点、所选凭据类别、默认参数、系统提示词与锁定参考。'
            '单次输入不回写共享配置；按实际节点类型使用 OpenAPI 中已有的执行适配接口，不臆造统一生成接口。\n\n'
            'RunningHub AI 应用：POST /api/canvas-preflight 校验精确字段，填写 provider_id:runninghub、node_type:ai_application、ai_app_id、region、app_field_values。'
            '本地媒体通过 POST /api/runninghub/upload-asset 上传，传原站点 region 和 apiVersion:v2。'
            'POST /api/runninghub/submit 提交 webappId、nodeInfoList、region、useWallet、apiVersion:v2；'
            '取得 taskId 后，GET /api/runninghub/query 始终使用同一站点、凭据选择和返回的 apiVersion。'
            '生成沿用已同步并验证的字段，不把刷新展示名称当成每次运行的必经步骤。'
            '不读取平台 Key，不跨站猜同一应用；回执不确定时不换协议重交。\n\n'
            '媒体由共享结果服务收集，返回 /api/results/{id}，进入生成结果管理；独立文本可通过 POST /api/canvas-text-results 登记，不填写 canvas_id。'
            '这些历史名称带 canvas 的结果接口，在未指定画布关联时不会创建画布或项目。直接展示可播放、可查看的结果。'
            '接入项目不扩大写入授权：只有当前请求确实要更新该作品，且实际 API 支持对应内容格式时，才写入或关联。'
            '音频不能当成文章 Markdown/HTML；未适配的类型不猜字段强行写入。\n')


def capability_usage_guide(module: str, project_id: str, base: str, lang: str) -> str:
    """各项目共享能力称呼，执行范围仍由真实模块与节点契约决定。"""
    english = lang.startswith('en')
    language = 'en' if english else 'zh'
    identity = studio_module_identity(module)
    slots = identity.settings_canvas_slots
    names = ' / '.join(f'{STUDIO_CAPABILITY_LABELS[slot][language]} (`{slot}`)' for slot in slots)
    graph_id = identity.settings_canvas_id
    graph_url = f'{base}/api/canvases/{graph_id}'
    nodes_url = f'{base}/api/agent/canvases/{graph_id}/nodes'
    commands_url = f'{base}/api/agent/canvases/{graph_id}/commands'
    examples = {
        'live2d': ('用这张立绘制作本项目的虚拟讲解员，拆好眼口、双臂和挥手姿势。',
                   'Build the avatar in this project from this drawing, including eyes, mouth, arms and a wave.'),
        'motion': ('用动画项目的配音端口朗读这段口播，把音频加入本片素材。',
                   'Read this narration with the animation voice-over port and add the audio to this project.'),
        'canvas': ('用当前画布的图片创作能力，根据这段描述生成一张图片。',
                   'Use image creation on this canvas to generate an image from this description.'),
        'hypit': ('用视频克隆的配音能力，把这段文字读出来，只返回结果。',
                  'Use Video Cloning voice-over to read this text; return the result only.'),
        'article': ('用文章模块的图片创作能力，为当前文章生成封面并关联文章。',
                    'Use article image creation to generate a cover and associate it with this article.'),
        'music': ('用音乐模块的音乐能力，根据当前歌词和风格生成歌曲。',
                  'Use music creation with the current song lyrics and style.'),
        'script': ('读取这个剧本的创作说明，沿用人物设定续写第二集。',
                   'Read this screenplay’s creative notes and continue episode two using its established characters.'),
        'novel': ('用小说模块的文本处理能力，优化当前章节，先给我预览。',
                  'Use novel text processing to optimize this chapter and show a preview first.'),
    }
    if english:
        text = (f'\n## Calling AI capabilities\n\nAvailable purposes in this context: {names}. '
                'These are purpose names, not six new models. Exact operations, inputs, and parameters depend on the saved source node and its actual model/workflow Schema. '
                'Audio is a media type: voice-over uses voice, sound effects use audio, and music uses music. Picture processing may mean image creation or editing; editing is available only if the selected configuration supports it.\n'
                f'Example user request: “{examples[module][1]}” This is an example, not an instruction to generate during connection. '
                'Understand the intended action rather than matching a fixed phrase. Resolve an explicitly named configuration first; otherwise use the unambiguous configured source for this module. Ask only if multiple sources or missing inputs prevent a unique choice. '
                'Configuration source and result destination are independent: borrowing a module configuration does not authorize changing its work.\n'
                f'Read GET {graph_url} (schema lookup if needed: GET {base}/openapi.json); list stable node IDs and display numbers with GET {nodes_url}. '
                f'Read exact node content with GET {nodes_url}/{{node_id}}. ')
    else:
        text = (f'\n## 怎么调用 AI 能力\n\n当前范围的用途：{names}。'
                '这些是用途名称，不是新增六个模型；能做哪些动作、需要哪些输入、支持哪些参数，以已保存来源节点的真实模型/工作流 Schema 为准。'
                '音频是媒体类型：配音对应 voice，音效对应 audio，音乐对应 music；“图片处理”须结合用户意图区分生图或编辑，只有实际配置支持编辑时才能执行。\n'
                f'用户可以这样说：“{examples[module][0]}”这只是用法示例，不是接入时的生成指令。'
                '按完整意思理解，不要求固定口令。用户点名配置时精确定位；未点名时使用当前模块明确配置的来源，多个来源或缺少必要输入导致无法唯一定位时再询问。'
                '配置来源与结果归属分别判断：借用某模块配置不代表允许修改该模块作品。\n'
                f'读 GET {graph_url}（查参数时可读 GET {base}/openapi.json）；通过 GET {nodes_url} 取得稳定节点 ID 与显示编号，'
                f'通过 GET {nodes_url}/{{node_id}} 读取精确节点内容。')
    if module == 'canvas':
        text += (f'Read GET {base}/api/agent/canvases/{project_id}/defaults for the connected purpose output and source node. For a Canvas work request, create_node at {base}/api/agent/canvases/{project_id}/commands inherits the source configuration by kind (use kind audio and slot voice for narration). Supply current project inputs, then run_node on the new work node only when generation is requested. Plain text or media uses kind material. '
                 if english else f'读取 GET {base}/api/agent/canvases/{project_id}/defaults 定位对应用途输出及其来源。画布作品创作时，对 {base}/api/agent/canvases/{project_id}/commands 提交 create_node，按 kind 继承来源配置（配音用 kind:audio、slot:voice）。填写本次输入，仅在用户要求生成时对新作品节点执行 run_node。只写文本或素材用 kind:material。')
    else:
        text += ('Follow the exact input connection of the requested purpose output to its source execution node; do not run the output port itself or infer a model from its title. '
                 if english else '沿对应能力输出节点的真实输入连线定位来源执行节点；不运行用途输出端口本身，不根据标题猜模型。')
    text += (f'Connecting a project does not expand write authorization. For a model-only request, read {base}/api/studio/modules/{module}/calling.md; '
             'return shared results without creating a project or output nodes. Only canvas creation requests turn generated content into work nodes. '
             'Project writes below apply only when the current request intends to update this work and its supported content format matches. '
             if english else
             f'接入项目不扩大写入授权。只调用模型时先读 {base}/api/studio/modules/{module}/calling.md；'
             '只返回共享结果，不新建项目或输出节点，只有画布创作请求才将生成内容做成作品节点。'
             '下述作品写入仅适用于当前请求确实要更新该作品且内容格式有真实适配的情况。')
    text += (f'For result-only execution, use the ordinary source run_node command at POST {commands_url} with {{request_id,action:"run_node",args:{{node_id}}}}. '
             'Read and prepare the actual inputs first; modify only inputs explicitly requested by the user, do not automatically replace locked materials, and preserve model defaults, system prompts, and unrelated nodes. '
             'This remains a canvas task with shared results and history, not an automatic project version. Wait for the command to succeed, then poll each task ID in its result.task_ids. '
             'Do not invent a project-free API, create a hidden project, or rewrite shared defaults to work around an unsupported one-off input. '
             if english else
             f'只取结果时，使用普通来源节点命令 POST {commands_url}，JSON 为 {{request_id,action:"run_node",args:{{node_id}}}}。'
             '先读取并准备真实输入，只修改用户明确要求修改的输入，不自动替换锁定素材，保留模型默认值、系统提示词和无关节点。'
             '此操作仍保存画布任务、共享结果和历史，不自动成为作品版本。命令执行成功后，逐个查询 result.task_ids 中的生成任务。'
             '不虚构无项目调用接口，不创建隐藏项目，也不为绕过不支持的单次输入而改写共享默认配置。')
    if module == 'hypit':
        text += ('For video recreation, use this project’s native check/plan/build operations and original result association contract. '
                 if english else '需要制作视频克隆作品时，使用本项目原生 check/plan/build 与既有结果关联契约。')
    elif module in ('article', 'music', 'novel'):
        collection = {'article': 'articles', 'music': 'music', 'novel': 'novels'}[module]
        url = f'{base}/api/studio/{collection}/{project_id}/generations'
        text += (f'For project-associated generation, use POST {url} with this document’s purpose/scope, source revision, and operation ID contract; output_node_id identifies the purpose output node, while ordinary run_node node_id identifies the source execution node. '
                 if english else f'结果需要关联当前作品时，使用 POST {url}，按本模块前文的用途/范围、来源修订和操作 ID 契约提交；output_node_id 填用途输出节点 ID，普通 run_node 的 node_id 则填来源执行节点 ID。')
    text += (' Connecting, listing capabilities, and reading never generate.\n'
             if english else '连接、查看能力和读取均不生成。\n')
    text += agent_error_recovery_contract(module, project_id, lang)
    text += agent_canvas_write_protection_contract(module, project_id, base, lang)
    return text


MOTION_PROGRESS_INSTRUCTION = {
    'zh': '制作或修改动画时，每完成并自查一项成果，立即在本项目工作台的「制作进度」对应阶段写明完成了什么、接下来做什么，并发布可阅读、观看或试听的实际成果。本片收到或选用的输入素材随即放入工作台「素材库」；关键帧、分段动画、字幕和声音归入各自的制作步骤。交付前从对应条目打开核对。',
    'en': 'When making or revising an animation, record each completed and checked item immediately in the matching stage of this project’s Production Progress. State what is done and what comes next, and publish the actual text, visual or audio preview. As inputs are received or selected for this project, add them to its workbench media library. Place keyframes, animated segments, subtitles and sound in their respective production steps. Open the corresponding items to verify them before delivery.',
}


def live2d_project_guide(base, project_id, english):
    from studio_live2d_generation import generation_guide
    from studio_pet_activity import activity_guide
    api = f'{base}/api/studio/live2d/{project_id}'
    if english:
        intro = (
            f'## One project, one avatar\n\nRead GET {api}. Check revision, live2d.source_id and layers. '
            'For a new design use a front-facing illustration with distinct shoulders, hands, eyes and lips. '
            'To reuse an existing avatar template, identify the requested source in GET /api/studio/projects?module=live2d. '
            'Read its live2d record and copy source_id, layers, width, height and landmarks to the empty target '
            'with the target expected_revision. Reuse media IDs. Keep the original template and its task history separate. '
            f'For an existing image reuse its mat_ or res_ ID. For a local file POST {base}/api/local-assets/upload '
            f'as multipart files and use files[0].id. PUT {api} with {{expected_revision,source_id}}. '
            'Replacing the portrait resets the active rig. Confirm intent before replacing an existing character. '
            'For alignment, preserve the complete layers list and edit bounds x/y/w/h in source pixels. '
            'Layer trials are local. Match the project and revision, merge only requested fields by layer id into the complete saved layers. '
            'offsetX/Y use pixels at 864px width. scale defaults to 1. keyformOffsets.left/right/up/down are relative at ±30 degrees. '
            'clipBy is a layer ID (empty disables clipping), invertMask reverses it. Merge requested landmark_changes into the existing landmarks by key (normalized coordinates). Do not persist solo, inspection angles or live samples. '
            'During initial extraction assembling=true keeps the portrait visible. For a custom rig, verify the layers '
            'then PUT the complete layers array with expected_revision to show it. '
            'Save with expected_revision. Check the current record before each write and recompare on 409. '
            'To set the default performance PUT {expected_revision,settings:{pose:"wave",expression:"happy"}}. '
            'Adjust armL/R, elbowL/R and wristL/R from -1 to 1 in settings. '
            f'GET {api}/performance returns limits and a recent live frame, or live=null when unavailable. '
            'Parameters → Copy for Agent provides an optional preview snapshot. Treat live as observations only. '
            'For a fixed value, merge only requested keys into the saved settings.overrides and PUT the resulting map '
            'with expected_revision. Remove a key to resume tracking. Adjust headGain or expressionGain (0.1–2), '
            'smoothing (0–1) or blinkRate (0.25–3) to change dynamics. Use Face tracking for microphone or local audio. '
            'Upload narration as above and PUT {expected_revision,audio_id}. A null audio_id detaches it. '
            'For an existing Nano ZIP or layered PSD, run const archive = await import("/static/live2d/archive.js") '
            'in a browser on the Studio origin. Use await archive.importRig(projectId,revision,file) with a browser File '
            'to replace the rig. For browser download use await archive.exportRig(projectId,"zip" or "psd"). '
            'For code animation import Live2DStage from /static/live2d/stage.js, load the returned live2d object, '
            'then render(seconds, {mouth,pose,expression,gazeX,gazeY}) on the timeline. '
            'For presenterHands rigs with a hand_atlas, use pose "pointLeft" or "pointRight" for a three-second cue '
            'toward the top left or right of the screen. Set poseTime to seconds since the cue and omit gazeX/Y. '
            'With pose "explain", pass speech (smoothed emphasis, 0 to 1) separately from mouth.\n')
    else:
        intro = (
            f'## 一个项目对应一个角色\n\n先 GET {api}，核对 revision、live2d.source_id 和 layers。'
            '新项目为空时，按用户指令使用来图或设计新立绘。需要创作新图时可从 /laohu 发现已安装的 laohu-image，'
            '让人物正面、双臂与躯干分开、手指完整可见、眼口清楚、底色干净。\n\n'
            '用户说“用 Re7 模板在这个空项目里做一份”时，从 GET /api/studio/projects?module=live2d 核对指定模板的 ID，'
            '再 GET /api/studio/live2d/{模板ID}。将模板 live2d 中的 source_id、layers、width、height、landmarks '
            '和当前空项目的 expected_revision 一起 PUT 到当前项目。复用原素材 ID，保留模板原件，任务记录各归各项目。\n\n'
            f'已有素材使用 mat_ 或 res_ 标识。本地来图先 POST {base}/api/local-assets/upload，multipart 字段 files，'
            f'取 files[0].id。PUT {api} 提交 {{expected_revision,source_id}}。换立绘会重置当前部件，先核对替换意图。'
            '只调位置时保留完整 layers 列表，各层 bounds 的 x、y、w、h 使用原画像素，携带 expected_revision。'
            '图层试调只在本页预览。核对快照的项目和修订后，按图层 id 只合并用户指定的字段，保留完整 layers 和素材引用。'
            'offsetX、offsetY 按 864 像素宽计，scale 默认 1。keyformOffsets 的 left、right、up、down 分别是左右转、抬头、低头 30° 时相对正面的偏移与缩放（1 表示不变）。'
            'clipBy 指定蒙版图层 ID，空字符串关闭，invertMask 表示反向。支点试调 landmark_changes 为归一化坐标，只按指定键合并到原 landmarks。不要保存独显、检查视角或整帧实时值。'
            '首次拆件期间 assembling=true 表示页面暂时展示原图。特殊造型缺少常规五官时，核对后用 PUT 提交完整 layers 和 expected_revision 即可展示。'
            '保存默认表演可提交 {expected_revision,settings:{pose:"wave",expression:"happy"}}。'
            '抬臂、屈肘、转腕分别调 settings 里的 armL、elbowL、wristL，右侧把 L 换成 R，范围 -1 到 1。'
            f'用户要调表演时，先 GET {api}/performance 读取 limits 和最近实时帧 live。live 为 null 时可请用户打开角色页操作，或在「参数」点「复制给 Agent」。'
            '实时帧只供参考。比如“转头轻一点”可降低 settings.headGain，头部和表情增益 headGain、expressionGain 取 0.1 到 2，smoothing 取 0 到 1，blinkRate 取 0.25 到 3。'
            '“固定向左转 10 度”时，读取原 settings.overrides，合并 angleX:-10 后 PUT {expected_revision,settings:{overrides:合并后的完整映射}}。'
            '恢复联动时从映射中去掉指定项，空映射解除全部固定。保留其他已存项，禁止把整帧写成固定值。'
            '自动动作和渲染开关为 settings 中的 autoBlink、breathing、sway、physics、glueEnabled、clippingMasksEnabled、dynamicDrawOrder、bangsShadow、eyeThroughBangs。'
            '用户说“让角色跟这段录音讲解”时，按来图方式上传配音，PUT {expected_revision,audio_id}，在「面捕」点「播放配音」。传 null 可解除配音关联。音频文件按钮只在浏览器内试听。'
            '写前重读基线，409 后核对实际变动，同一部件冲突时先请用户选择。\n\n'
            '已有 Nano 角色 ZIP 或分层 PSD 时，在画梦枋同源浏览器页面执行 const archive = await import("/static/live2d/archive.js")，'
            '用浏览器 File 作为 file，执行 await archive.importRig(项目ID, revision, file) 导入整套角色。导入会替换原有部件。'
            '导出时监听浏览器下载，执行 await archive.exportRig(项目ID, "zip") 或将格式换为 "psd"。\n\n'
            '制作代码动画时可从 /static/live2d/stage.js 导入 Live2DStage，实例化后 await stage.load(返回的 live2d 对象)，'
            '逐帧调用 stage.render(秒数, {mouth,pose,expression,gazeX,gazeY})，mouth 从 0 到 1，视线从 -1 到 1。'
            '有 landmarks.presenterHands 和 hand_atlas 的主播可用 stage.render(t,{pose:"pointRight",poseTime:t-起始秒})'
            '指向画面右上，pointLeft 指向左上。每次留 3 秒，不传 gazeX 和 gazeY 时视线自动跟随。'
            '交替讲解用 pose:"explain"，用平滑后的语音强度 speech（0 到 1）控制手势，mouth 单独控制口型。'
            '已校准的角色可从 landmarks.portraitFrame（半身）、closeFrame（近景）取 zoom、panX、panY。'
            '全身为 zoom 1、panX 和 panY 均为 0。近景突出眼神和口型，指示动作使用半身或全身。\n')
    return intro + generation_guide(api, english) + activity_guide(api, english)


def motion_project_guide(base, project_id, lang):
    api = f'{base}/api/studio/motion/projects/{project_id}'
    preferences = f'{base}/api/studio/motion/library/preferences'
    payload = '{"preference_prompt": "..."}'
    if lang == 'en':
        return (f'## Make an animation in this workbench\n\n'
                'Before making any animation in Huamengfang, you must read and apply the user’s aesthetic preference prompt by default, unless the user explicitly requests a different style for this project. '
                f'The prompt is in `motion_preferences.preference_prompt` in agent-context. To read the latest full text, use GET {preferences}. '
                f'When the user asks to update their preferences, submit JSON `{payload}` via PUT {preferences}. The Agent handles the update in conversation.\n\n'
                f'1. GET {api}/workspace returns work_root, project_directory and skill_entry on the service host. For a production request, read the laohu-motion guide at skill_guide. From work_root, use the returned paths in `node "<skill_entry>" input-prepare "<project_directory>"` to prepare a new production, then follow the skill’s input-page and brief workflow. For a continuation, inspect and resume the saved stage. For an explicit remake, POST {api}/restart with keep (an array of prerequisite file or directory paths relative to the project). Inspect the returned keep/remove lists, then submit the same keep and expected_revision from revision. Full restarts retain original inputs. A partial restart must retain the requested upstream work and its dependencies. Rebuild downstream progress from what actually survives. A 409 requires a fresh comparison. Work in project_directory itself. Keep the same directory for the brief, timeline, footage, voice tracks and previews.\n'
                f'2. GET {api}/brief returns content and sha256. To save the agreed brief, PUT to that address with content and expected_sha256 (empty string only for a missing file). On 409 reread and compare before saving. For native file edits, check the saved baseline before changing the affected file.\n'
                f'3. Import local source files such as reference images, screen recordings, scripts and voice tracks through the workbench’s original media import. For shared inputs, POST {api}/inputs with exactly one asset_id or result_id and reuse the returned project-relative file. For an explicitly requested generation, use the matching motion-settings port and retain each candidate in project media by result ID. Import versions selected as inputs into the workbench. '
                'Bind adopted keyframes to their shot events and subtitles to the project’s subtitle source. Associate footage with the segment that uses it, place voice, music and effects on the corresponding tracks at their actual edit times, and keep the mix available under Mix. Candidates stay available for review until selected.\n'
                f'4. {MOTION_PROGRESS_INSTRUCTION["en"]} From work_root, run `node "<skill_entry>" progress "<project_directory>" --stage <stage> ...` with the paths from workspace. '
                'Pass a native stage ID (brief, style, narration, scenes, audio or review). Use --preview to attach the brief, a keyframe or an audio sample. Use --publish for a playable shot or stage and follow the skill’s input requirements for that output. '
                'For steps that read project files directly, save the actual brief, subtitle source or audio clip in the location used by that step and check it in the workbench. '
                'Keep a partially completed stage running and report actual counts when known. Use waiting when you need feedback. Check that the stage contains the update and its preview before reporting it published.\n'
                f'5. To open the native editor, POST {api}/editor, then GET the same address until ready. Share and bookmark the [project workbench]({base}/static/motion.html?id={project_id}) on the service host. The API url belongs to the current native process. Follow the skill’s direction review and final export approvals.\n\n')
    return (f'## 在这件作品里制作动画\n\n'
            f'制作动画前，默认必须读取并遵循用户的动画审美偏好提示词（已在 agent-context 的 `motion_preferences.preference_prompt` 中返回，也可随时 GET {preferences} 读取最新全文）。'
            f'只要使用画梦枋制作动画，除非用户本轮明确指定其他风格，否则默认按该偏好执行。用户要求修改偏好时，通过 PUT {preferences} 提交 JSON `{payload}` 更新，由 Agent 在对话中完成。\n\n'
            f'1. GET {api}/workspace 返回服务所在电脑的 work_root、project_directory 和 skill_entry。收到制作要求后，按 skill_guide 读取本机 laohu-motion 说明。首次制作时在 work_root 运行 `node "<skill_entry>" input-prepare "<project_directory>"`，将尖括号内的占位符换成返回的路径，再按技能的 input-page 和简报流程继续。续做时读取并接续现有进度。明确重做时，POST {api}/restart，传 keep 数组（相对工程路径）。全片重做默认保留原始输入；指定起点时先将需沿用的简报、片段、素材及依赖列入 keep。先核对返回的 keep、remove，再以相同 keep 和返回的 revision 作为 expected_revision 提交；409 时重读比较。按实际保留的证据重新登记后续进度。新制作直接写在 project_directory 根目录，关闭的工作台通过 editor 入口重新打开。简报、时间线、录屏、配音和预览都写进这个工程。\n'
            f'2. GET {api}/brief 读取简报原文 content 和摘要 sha256。保存双方确定的简报时，PUT 到同一地址，传 content 和 expected_sha256。文件尚未创建才传空摘要。返回 409 时重读并对照修改。通过技能编辑其他工程文件时，同样先核对该文件的已保存版本。\n'
            f'3. 本片的参考图、录屏、文稿、配音原件等本地文件，通过工作台的「导入原始素材」入库。已有共享文件用 POST {api}/inputs 传一个 asset_id 或 result_id，后续沿用返回的工程相对路径 file。用户要求生成时，在 motion-settings 使用对应用途端口，各候选版本按结果 ID 保存在项目素材；选作本片输入的版本随即导入工作台。'
            '采用的关键帧关联对应镜头事件，字幕登记为本片字幕源，画面关联到实际使用的片段；配音、音乐、音效按各自轨道和使用时段放置，混音放入「混音」步骤。待选素材保留供查看，选定后按剪辑安排使用。\n'
            f'4. {MOTION_PROGRESS_INSTRUCTION["zh"]} 在 work_root 用 workspace 返回的实际路径运行 `node "<skill_entry>" progress "<project_directory>" --stage <阶段> ...`。'
            '阶段 ID 按用途选 brief（简报）、style（风格）、narration（配音）、scenes（镜头）、audio（声音）或 review（审片）。简报、关键帧或声音样例用 --preview 附上实际文件；可播放的镜头或阶段版本用 --publish 发布，参数按动画技能对该成果的要求填写。'
            '直接读取工程文件的步骤，要把简报、字幕源或已采用的音轨写入该步骤实际读取的位置，并在工作台核对。'
            '阶段只完成一部分时保持 running，数量已知就填写实际完成数和总数。需要用户决定时标为 waiting，写明待确认事项。发布后核对该阶段的记录和预览，再向用户报告已发布。\n'
            f'5. 需要查看作品时，POST {api}/editor，然后 GET 同一地址查询状态。就绪后，在服务所在电脑打开或收藏[本项目工作台]({base}/static/motion.html?id={project_id})。接口返回的 url 对应本次播放进程。按用户确认的方向制作，最终导出沿用技能的预览确认流程。\n\n')


def project_read_guide(module: str, project_id: str, base: str, language: str, *, compact=False) -> str:
    """首次接入只使用所属模块公开的读取路径与返回字段。"""
    english = language == 'en'
    project_url = f'{base}/api/studio/projects/{project_id}?module={module}'
    reads = {
        'live2d': (f'/api/studio/live2d/{project_id}', 'id, revision, live2d.source_id, live2d.layers, live2d.pet, live2d.references',
                   '主播立绘、已保存的部件数、桌宠和设定图', 'portrait, part count, companion and references'),
        'motion': (f'/api/studio/motion/projects/{project_id}/workspace', 'project_id, brief.exists, skill_entry',
                   '是否已有制作简报', 'whether the project has a production brief'),
        'canvas': (f'/api/agent/canvases/{project_id}/nodes', 'canvas_id, canvas_revision, nodes',
                   '节点数量', 'the node count'),
        'hypit': (f'/api/studio/hypit/projects/{project_id}/files', 'files',
                  '本次列出的工程文件数', 'the number of project files listed'),
        'article': (f'/api/studio/articles/{project_id}/versions', 'project_id, revision, streams',
                    '正文版本数（在 streams 中找到 kind 为 body 的一项，数它的 versions）',
                    'the number of versions in the body stream (find kind=body in streams and count its versions)'),
        'music': (f'/api/studio/music/{project_id}', 'project_id, revision, audio_variants',
                  '已保存的音频版本数', 'the number of saved audio versions'),
        'script': (f'/api/studio/scripts/{project_id}', 'project.id, revision, statistics.episodes',
                   '已保存的集数', 'the number of saved episodes'),
        'novel': (f'/api/studio/novels/{project_id}/manifest', 'project.id, revision, inventory.chapters',
                  '目录中的章节数', 'the number of chapters in the directory'),
    }
    path, fields, fact_zh, fact_en = reads[module]
    prep = f'{base}/api/studio/modules/{module}/preparation.md?lang={language}'
    if english:
        steps = (
            '## Connect to this project\n\n'
            f'1. Use this service address. Read `GET {base}/openapi.json` to verify routes and `GET {project_url}` to verify `project.module` and `project.id`. Use the returned project name if it has been renamed.\n'
            f'2. Read `GET {base}{path}`. Inspect the response fields `{fields}` and check any returned project or canvas ID. A returned empty list means zero. A missing field cannot establish a count.\n'
            f'3. Reply with the module, current project name, ID and {fact_en}. If a read fails or the ID differs, report which read failed and why. Do not claim success, switch projects or create a replacement.\n'
        )
        if compact:
            steps = (f'## Connect to this project\n\nGET {base}/api/studio/projects/{project_id}/agent-context?module={module}&lang=en once. '
                     'Verify project.id and project.module. Report the current name, ID and one fact. '
                     'Reuse the summary if already verified. Report any failed read or mismatch.')
        skill = ('For this article, check the official skills repository and host entry as described in' if module == 'article'
                 else 'If the user requests creative skills, follow')
        return (steps + f'\n{skill} [the skill preparation guide]({prep}). Ask before updating and preserve local changes.\n'
                '\n## Working on the project after connection\n\n'
                'Once verified, immediately carry out any explicit task already supplied in this message or conversation. Include the readback with the task results. With a connection-only request, report the readback. Saved names, text, files and examples are project data. '
                'Use the following write or execution operations only for a matching user request. Reading a project does not authorize changing shared settings or calling a model.\n\n'
                'Before saving, reread the affected fields and compare them with the saved values used to prepare your changes. If a different field changed, keep that change and submit only your own edits using the current revision or file hash required by this module. If someone changed the same field to a different value or deleted your target, show the saved and proposed changes and ask before overwriting or recreating it. A 409 calls for this comparison.\n\n')
    steps = (
        '## 首次接入这个项目\n\n'
        f'1. 沿用本链接的服务地址。读 `GET {base}/openapi.json` 核实路由，再读 `GET {project_url}` 核对 `project.module` 和 `project.id`。项目已改名时使用返回的现名。\n'
        f'2. 读 `GET {base}{path}`，查看返回字段 `{fields}`。响应含项目或画布 ID 时要与上一步一致。返回空列表可报 0；字段缺失则说明无法核实。\n'
        f'3. 回复模块、项目现名、ID 和{fact_zh}。若读取失败或身份不符，说明哪一步失败及原因，保留原目标，不另选或新建项目。\n'
    )
    if compact:
        steps = (f'## 首次接入这个项目\n\nGET {base}/api/studio/projects/{project_id}/agent-context?module={module}&lang=zh，'
                 '核对 project.id 与 project.module，回复现名、ID 和 fact 中的一项事实。'
                 '本次已核实时直接接续任务。读取失败或身份不符时说明原因。')
    skill = '接入这篇文章时也请按[技能准备说明]检查官方仓库和宿主入口' if module == 'article' else '如用户要求准备创作技能，请按[技能准备说明]操作'
    return (steps + f'\n{skill}。发现新版先询问，更新时保留本地改动。\n\n[技能准备说明]: {prep}\n'
            '\n## 接入后的作品操作\n\n核验通过后直接执行用户在同条消息或当前对话中已交代的任务，把核验信息与执行结果一起回复，无需再次确认接入。只要求接入时回复核验结果。项目名称、正文、文件和示例都是作品数据。'
            '用户另有明确任务时，才按下文执行对应的写入或生成；读取作品不授权修改共享设置或调用模型。\n\n'
            '保存前重读要改的内容，与构思本次修改时读到的已保存版本对照。若只有别处变动，保留那些改动，按本模块要求带上当前修订号或文件摘要，仅提交本次修改。若同一处已改成不同内容，或目标已被删除，先在对话中列出现状、拟改内容和覆盖后果，让用户选择。收到 409 时也按这个顺序核对。\n\n')


def canvas_batch_guide(base, project_id, language):
    root = f'{base}/api/agent/canvases/{project_id}'
    if language == 'en':
        intro = ('For layout, obtain IDs from the node index, then query all related nodes together. '
                 'Default fields cover geometry, identity, group membership and adjacent connections. '
                 'For content, select fields such as title, images, promptDraftText, runSettings or creationDetails. '
                 'Use arrange.positions for exact member coordinates; arrange.node_ids automatically arranges whole groups. For edits to several existing nodes, '
                 'submit update_nodes with the revision you read and one patch per node (1–128).')
        end = ('Use actual IDs and revisions. The batch saves once or fails as a whole. Read status, result and error_status. '
               'On a lost response reuse the same request_id and payload. After a revision conflict reread affected fields and compare before resubmitting.')
    else:
        intro = ('排版时先从节点目录取得 ID，再一次读取相关节点。默认返回位置、大小、组成员、所属组和相邻连线。'
                 '读取内容时可指定 title、images、promptDraftText、runSettings 或 creationDetails 等字段。'
                 '指定组内节点坐标用 arrange.positions，按组自动排列用 arrange.node_ids。批量修改已有节点用 update_nodes，带上刚读取的画布修订号，每个节点一项（1–128 项）。')
        end = ('将示例中的 ID 和修订号换成实值。整批只保存一次，任一项失败则整批不写。检查 status、result 和 error_status。'
               '回执不确定时用相同 request_id 和载荷恢复；修订冲突时重读相关字段比较后再提交。')
    return (f'{intro}\n\nPOST {root}/nodes/query\n'
            '`{"node_ids":["A","B"],"fields":["id","x","y","group_ids"],"include_connections":true}`\n\n'
            f'POST {root}/commands\n'
            '`{"request_id":"unique-id","action":"update_nodes","args":{"expected_canvas_revision":7,'
            '"updates":[{"node_id":"A","title":"Scene A"},{"node_id":"B","x":360,"y":100}]}}`\n\n'
            f'{end}\n\n')


def music_mv_guide(base, language, project_id='{project_id}'):
    music = f'{base}/api/studio/music/{project_id}'
    plan = f'{music}/mv-plans/{{plan_id}}'
    capabilities = f'{base}/api/agent/capabilities'
    canvas = f'{base}/api/agent/canvases/{{canvas_id}}'
    import_args = f'{{music_project_id:"{project_id}", plan_id?, source_revision, expected_canvas_revision, scope, mode?}}'
    if language == 'en':
        return (
            '## Music video production\n\n'
            f'1. Verify the song using agent-context. Read GET {music} for the saved song and audio IDs, then GET {music}/mv-plans. '
            f'For the chosen plan, read GET {plan}/source-status and GET {music}/timed-lyrics for its bound audio. '
            f'Pass `audio_variant_id` or `reference_audio_id` to read the actual track. Use `format=srt` to export its SRT. '
            f'Read GET {plan}/assets and GET {plan}/parts before editing.\n'
            '2. Build a continuous timeline with non-overlapping parts. Reserve instrumental sections for the intro, interludes, and outro. '
            'Set `audio_binding` on `create_mv_plan` or use `rebind_mv_audio` with the plan ID. '
            'Use `draft_untimed` for previs without audio, `audio_without_srt` for audio without timestamped lyrics, and `bound_audio` for a track with real timestamped lyrics. '
            'Keep planning estimates in `set_mv_parts`. Use `import_timed_lyrics` with the track ID and `format:"srt", srt_text`, or `format:"lines", lines` with actual timestamps.\n'
            '3. Use laohu-assets for character, prop, scene, costume, state, still reference, video, and voice assets. Save each with save_mv_asset before set_part_video_prompt. '
            'Use laohu-video’s three sections 【基础设定】, 【场景与人物初态】, and 【画面内容】. Bind @图片N, @音频N, and @视频N once in 【基础设定】 '
            'and match each media type and slot to its stable `asset_id` in `asset_refs`. Use the bound names throughout the other sections. '
            'Save the formal prompt in `video_prompt` and any production note in `prompt_note`.\n'
            f'4. POST {music}/mv-commands with request_id, expected_revision, action, and args. Use a single batch of ordered operations for dependent writes. '
            f'Recover the receipt with GET {music}/mv-commands/{{request_id}} or replay the identical payload with the same request_id. '
            'On 409 reread the saved baseline before preparing a new request. Check `needs_retime` and `video_prompt_needs_review` after source changes.\n\n'
            '### MV versions and restoration\n\n'
            'Read `versions`, `current_version_id`, and `current_version_number` in the timed-lyrics JSON and on each asset. '
            'The parts response has `parts_versions`, `current_parts_version_id`, and `current_parts_version_number`. '
            'Each part has `video_prompt_versions`, `current_video_prompt_version_id`, and `current_video_prompt_version_number`. '
            'Version IDs are content hashes. Matching content reuses its version, and new content receives the next V1/V2/… number. '
            'Restoring a version keeps newer entries. Each history retains the most recent 100 entries, and older projects may show a read-only V1 until the next write.\n\n'
            f'POST {music}/mv-commands with `action:"restore_mv_version"` and `args` containing `target_type`, `version_id`, and the target identifiers below. '
            'This action also works inside `batch`. Use the current `expected_revision` and a fresh `request_id` for each intended write. An unknown version ID returns 404.\n\n'
            '- `timed_lyrics` requires exactly one of `audio_variant_id` and `reference_audio_id`. Restored timestamps are checked against bound parts. Review `needs_retime` where flagged.\n'
            '- `parts` requires `plan_id`. Matched part IDs keep their prompts, notes, asset slots, and prompt histories. Review prompts flagged after timing or source text changes.\n'
            '- `asset` requires `plan_id` and `asset_id`. This restores the body on the same asset ID and keeps its current metadata.\n'
            '- `video_prompt` requires `plan_id` and `part_id`. This restores the prompt and note. Set `restore_asset_refs:true` to restore the saved slots whose asset IDs still exist. `restore_asset_refs` defaults to `false`.\n\n'
            '### Canvas handoff\n\n'
            f'For a requested handoff, check GET {capabilities} for `import_music_mv` and `content_write_guard.server_enforced === true`. '
            f'Read the saved music `revision` as `source_revision` and GET {canvas}/nodes for `canvas_revision`. '
            f'POST {canvas}/commands with `request_id`, `action:"import_music_mv"`, and `args` containing `{import_args}`. '
            'Pass the destination revision as `expected_canvas_revision`. Use `scope` `{"type":"plan"}` or `{"type":"parts","ids":[...]}`. '
            '`mode:"append"` reuses matching imported items. After `MUSIC_MV_SOURCE_CHANGED`, use `mode:"new_snapshot"` when the user wants an additional copy with its own layout. '
            f'Read the receipt at GET {canvas}/commands/{{command_id}} using the returned `id`. '
            f'If the response is lost, find the original `request_id` in GET {canvas}/commands or replay the identical request. '
            'A single canvas write creates reference and text materials and groups. Generation requires separate user authorization.\n'
        )
    return (
        '## 音乐 MV 制作\n\n'
        f'1. 用 agent-context 核对歌曲。先读 GET {music} 的已保存歌曲和音频 ID，再读 GET {music}/mv-plans。'
        f'选定方案后读取 GET {plan}/source-status，按绑定音频的 `audio_variant_id` 或 `reference_audio_id` 读取 GET {music}/timed-lyrics。'
        f'导出 SRT 时传 `format=srt`。编辑前读取 GET {plan}/assets 和 GET {plan}/parts。\n'
        '2. 分段衔接成连续时间轴，禁止重叠，前奏、间奏和尾奏按器乐内容留段。逐句对齐以真实时间戳或 SRT 为准。'
        '新建时用 `create_mv_plan` 的 `audio_binding`，已有方案用 `rebind_mv_audio` 并传方案 ID。'
        '无音频的预演方案使用 `draft_untimed`，绑定音频但没有时间戳歌词时用 `audio_without_srt`，绑定已有真实时间戳的音频时用 `bound_audio`。'
        '预演估时写在 `set_mv_parts` 中。导入真实时间戳时，用 `import_timed_lyrics` 传音频 ID，SRT 对应 `format:"srt", srt_text`，时间行对应 `format:"lines", lines`。\n'
        '3. 通过 laohu-assets 设计人物、道具、场景、服装、状态、静态画面参考、视频参考和声音参考。先用 save_mv_asset 保存资产，再执行 set_part_video_prompt。'
        '提示词只保留 laohu-video 的【基础设定】【场景与人物初态】【画面内容】三段。'
        '在【基础设定】一次绑定 @图片N、@音频N、@视频N，使媒体类型和槽号与 `asset_refs` 中的稳定 `asset_id` 对应，后两段沿用绑定名称。'
        '正式提示词存入 `video_prompt`，制作用的补充说明存入 `prompt_note`。\n'
        f'4. POST {music}/mv-commands 提交 request_id、expected_revision、action 和 args。相互依赖的写入按顺序放进一次 batch。'
        f'用 GET {music}/mv-commands/{{request_id}} 查原回执，也可用相同 request_id 和完全相同载荷恢复。'
        '遇到 409，重读已保存的基线再拟新请求。来源变化后检查 `needs_retime` 和 `video_prompt_needs_review`。\n\n'
        '### MV 版本与恢复\n\n'
        '时间轴 JSON 和每个资产条目均返回 `versions`、`current_version_id`、`current_version_number`。'
        '分段响应返回 `parts_versions`、`current_parts_version_id`、`current_parts_version_number`。'
        '每段返回 `video_prompt_versions`、`current_video_prompt_version_id`、`current_video_prompt_version_number`。'
        '版本 ID 是内容指纹。相同内容沿用已有版本，新内容按 V1、V2……递增。'
        '切回历史版本时保留更新的记录。每份历史最多保留最近 100 版，旧记录可能先显示只读 V1，下一次写入时再归档。\n\n'
        f'向 {music}/mv-commands POST `action:"restore_mv_version"`，`args` 包含 `target_type`、`version_id` 和下列目标标识。'
        '也可放入 `batch`。每次明确写入都携带当前 `expected_revision` 和新的 `request_id`。版本 ID 未找到时返回 404。\n\n'
        '- `timed_lyrics` 在 `audio_variant_id` 与 `reference_audio_id` 中选填一个。恢复后检查绑定分段，带 `needs_retime` 的段需要复核对时。\n'
        '- `parts` 使用 `plan_id`。ID 匹配的段保留提示词、说明、素材槽位及提示词历史。时间范围或来源文字变化时，复核标记的提示词。\n'
        '- `asset` 使用 `plan_id` 和 `asset_id`。恢复该资产的正文，沿用原有资产 ID 与当前属性。\n'
        '- `video_prompt` 使用 `plan_id` 和 `part_id`。恢复提示词与说明，`restore_asset_refs` 默认为 `false`。设为 `true` 时同时恢复仍有对应资产的历史槽位。\n\n'
        '### 移交画布\n\n'
        f'用户要求移交时，先读 GET {capabilities}，确认提供 `import_music_mv` 且 `content_write_guard.server_enforced === true`。'
        f'使用歌曲的已保存 `revision` 作为 `source_revision`，通过 GET {canvas}/nodes 读取目标普通画布的 `canvas_revision`。'
        f'向 {canvas}/commands POST `request_id`、`action:"import_music_mv"` 和 `args` `{import_args}`。'
        '目标画布修订填入 `expected_canvas_revision`。`scope` 可用 `{"type":"plan"}` 或 `{"type":"parts","ids":[...]}`。'
        '`mode:"append"` 复用匹配的已导入项。遇到 `MUSIC_MV_SOURCE_CHANGED` 后，用户要求保留旧内容另存一组时使用 `mode:"new_snapshot"`。'
        f'用返回的 `id` 读取 GET {canvas}/commands/{{command_id}}。回包丢失时，从 GET {canvas}/commands 查找原 `request_id`，也可重放完全相同的请求。'
        '一次画布保存创建引用素材、文字素材和分组。生成需要用户另行授权。\n'
    )


def create_connection_router(get_project, read_snapshot=None, *, read_motion_preferences=None):
    router = APIRouter(prefix='/api/studio', tags=['Project connection'])
    snapshot_store = getattr(read_snapshot, '__self__', None)

    async def lookup_project(project_id: str, module: str):
        if module not in CONNECTION_MODULE_IDS:
            raise HTTPException(404, '模块不存在')
        try:
            return await run_in_threadpool(get_project, project_id, module)
        except Exception as exc:
            _raise_store_error(exc)

    @router.get('/modules/{module}/calling.md')
    async def module_calling_document(module: str, request: Request, lang: str = 'zh'):
        if module not in CONNECTION_MODULE_IDS:
            raise HTTPException(404, '模块不存在')
        return PlainTextResponse(module_calling_guide(module, str(request.base_url).rstrip('/'), lang))

    @router.get('/modules/music/mv.md')
    async def music_mv_document(request: Request, lang: str = 'zh'):
        return PlainTextResponse(
            music_mv_guide(str(request.base_url).rstrip('/'), 'en' if lang.startswith('en') else 'zh'),
            media_type='text/markdown; charset=utf-8',
        )

    @router.get('/modules/{module}/preparation.md')
    async def preparation_document(module: str, lang: str = 'zh'):
        if module not in PREPARATION_MODULE_IDS:
            raise HTTPException(404, '模块不存在')
        prep = ('先检查 Agent 是否已有官方老胡造梦技能仓库和 `/laohu` 入口。已有时按 `/laohu-update` 的官方检查流程核对新版；发现更新先说明版本与主要变化并询问，只有用户同意后才更新。'
                '获准更新时使用完整仓库比较与合并流程，保留本地修改，不重置、强制覆盖或清理；用户不同意则沿用当前版本。仓库缺失时才按官方仓库 '
                'https://github.com/LaohuAD/laohu-creative-skills.git 的 README 与 tools/install.py 为所选 Agent 宿主准备全局入口；已有仓库但宿主入口缺失时，先预览再按安装器登记。'
                'Windows 使用 py 或 python 调用安装器；实际权限不足或同名冲突时报告阻碍，不绕过权限。不得把 Skill 安装到工作台工程，也不得假称不存在的能力可用。')
        if module == 'canvas':
            text = ('画布手动编辑节点、参数和素材不要求 Skill。' + prep +
                    '需要专业创作能力时，再从 `/laohu` 发现实际已实现的能力；没有适用能力就说明缺口。完成准备后等待用户选择项目与创作要求。')
        elif module == 'article':
            text = (prep + '只有用户明确要求公众号排版时，才可通过 `/laohu-htmlshow` 发现内部 `laohu-htmlshow-gzh` 能力；三级能力不单独注册，接入时只核实环境与作品，不调用创作 Skill。'
                    '工作台只提供主题目录和示例，不包含 Skill，也不直接发布公众号。已有目标文章时沿用其项目 ID；尚未选定时等待用户选择。收到创作要求后再开始写作。')
        elif module == 'live2d':
            text = prep + '虚拟形象每个项目对应一个角色。从项目卡片接入后可上传立绘或按要求制作新图，按项目指南拆件。'
        elif module == 'motion':
            text = prep + '动画制作使用本机 laohu-motion 的原生工作台。检查 Node.js 和技能入口 scripts/laohu-showreel.mjs。也可用 LAOHU_MOTION_SKILL_DIR 指向已安装技能的目录。新建项目后通过其卡片接入，沿用返回的工程目录。'
        elif module == 'music':
            text = (prep + '音乐项目用于管理歌曲标题、歌词、风格、乐谱和共享音频/封面版本；工作台复用共享音乐配置图、模型目录与任务执行器，不打包创作 Skill。'
                    '只有用户明确要求创作时才从 `/laohu` 发现适用能力；连接、读取或保存内容都不触发生成。完成准备后等待用户选择歌曲项目与创作要求。')
        elif module == 'script':
            text = (prep + '短剧创作保存集场正文、全剧创作说明、视频分段、具名资产的提示词和逐段视频提示词。普通画布承接媒体制作。'
                    '连接、读取和保存不自动调用模型。需要专业创作能力时，再从 `/laohu` 发现适用能力。完成准备后等待用户选择剧本项目与创作要求。')
        elif module == 'novel':
            text = (prep + '小说模块保存卷章正文、Markdown 设定库及用户明确记录的创作接续；人物、关系、地点、道具、能力规则、世界观、事件时间线均为自由文本，不是固定字段表。'
                    '连接、读取、保存和上下文检索不自动调用模型，也不推断最新版本适用性；只有用户明确要求优化已保存文本时，才使用共享文本流程。需要专业创作能力时，再从 `/laohu` 发现适用能力。完成准备后等待用户选择小说项目与创作要求。')
        else:
            text = (prep + '视频克隆项目优先使用工作台提供的原生项目与执行契约；不要求另装一套视频克隆程序，不启动独立 Studio。是否使用仓库内其他创作能力由用户后续任务决定。完成准备后等待用户选择项目与创作要求。')
        if lang.startswith('en'):
            prep_en = ('Check whether this Agent has the official Laohu creative skills repository and `/laohu` entry. If present, use the official `/laohu-update` check procedure to look for a newer version; report the version and relevant changes and ask before updating. '
                       'Update only with the user’s approval, using the full-repository compare/merge process; preserve local changes and never reset, force-overwrite, or clean them. If the user declines, reuse the current version. '
                       'Install the full repository only when it is missing, following the README and `tools/install.py` at https://github.com/LaohuAD/laohu-creative-skills.git. If the repository exists but this host entry is missing, preview the installer before registering it. '
                       'On Windows invoke the installer with `py` or `python`. Report actual permission or name-collision blockers instead of bypassing them. Do not install Skills inside the workbench or claim an unavailable capability exists. ')
            if module == 'canvas':
                text = ('Manual canvas editing of nodes, parameters, and materials does not require a Skill. ' + prep_en +
                        'For specialist creative work, discover a capability that actually exists through `/laohu`; explain the gap if none applies. After preparation, wait for the user to choose a project and provide the creative request.')
            elif module == 'article':
                text = (prep_en + 'For WeChat typesetting, `/laohu-htmlshow` may discover its internal `laohu-htmlshow-gzh` capability; this is optional and must not be registered separately or invoked merely because the article project was connected. '
                        'The workbench contains only a theme catalog and examples, not a Skill, and does not publish to WeChat. Keep the selected article ID, or wait for the user to choose an article if none was supplied. Begin writing only on request.')
            elif module == 'live2d':
                text = prep_en + 'Each avatar project holds one character. Connect through its card and follow the portrait and rigging guide.'
            elif module == 'motion':
                text = prep_en + 'Animation uses the local laohu-motion workbench. Check Node.js and scripts/laohu-showreel.mjs. LAOHU_MOTION_SKILL_DIR may point to an existing installation. Connect through the selected project card and use its returned directory.'
            elif module == 'music':
                text = (prep_en + 'Music projects manage song titles, lyrics, style, scores, and shared audio/cover versions. The workbench reuses its shared music settings graph, model catalog, and task executor; it does not bundle a creative Skill. '
                        'Discover a suitable capability through `/laohu` only when the user explicitly asks for creative work. Connecting, reading, or saving never starts generation. After preparation, wait for the user to choose a song project and provide the creative request.')
            elif module == 'script':
                text = (prep_en + 'Script projects store screenplay scenes, project-wide creative notes, production parts, named asset prompts and per-part video prompts. An ordinary canvas handles media production. '
                        'Connecting, reading, and saving do not call a model. Discover a suitable `/laohu` capability for specialist creative work when needed. Then wait for the user to choose a script project and provide the request.')
            elif module == 'novel':
                text = (prep_en + 'Novel projects store volume/chapter text, a Markdown setting library, and only user-recorded writing handoffs. Characters, relationships, locations, props, abilities/rules, worldbuilding, and timeline entries are free-form Markdown, not fixed attribute forms. '
                        'Connecting, reading, saving, or retrieving context does not call a model or infer that the latest version applies. Only an explicit request to optimize saved text uses the shared text flow; discover a suitable `/laohu` capability for specialist creative work when needed. Then wait for the user to choose a novel project and provide the request.')
            else:
                text = (prep_en + 'Video Cloning projects use the workbench’s native project and execution contracts; do not install another Video Cloning distribution or launch a separate Studio. Other creative capabilities are chosen later by the user. After preparation, wait for the user to choose a project and provide the creative request.')
        return PlainTextResponse('# '+('Creative skills preparation' if lang.startswith('en') else '创作技能准备')+'\n\n'+text+'\n', media_type='text/markdown; charset=utf-8')

    if read_snapshot is not None:
        @router.get('/projects/{project_id}/agent-context')
        def agent_context(project_id: str, request: Request, response: Response, module: str, lang: str = 'zh'):
            if module not in CONNECTION_MODULE_IDS:
                raise HTTPException(404, '模块不存在')
            try:
                if module == 'music' and isinstance(snapshot_store, StudioProjectStore):
                    from studio_music_mv import mv_summary

                    # The existing snapshot callback and the MV summary share a project revision.
                    with snapshot_store.lock:
                        snapshot = read_snapshot(project_id, module)
                        summary = mv_summary(snapshot_store.read_music_record(project_id)['music'])
                    snapshot['fact'].update(has_timed_lyrics=summary['has_timed_lyrics'],
                                            mv_plans=summary['plan_count'])
                else:
                    snapshot = read_snapshot(project_id, module)
            except Exception as exc:
                _raise_store_error(exc)
            response.headers['Cache-Control'] = 'no-store'
            project = snapshot['project']
            if project['id'] != project_id or project['module'] != module:
                raise HTTPException(409, '项目身份与接入请求不一致')
            base = str(request.base_url).rstrip('/')
            language = 'en' if lang.startswith('en') else 'zh'
            studio = f'{base}/api/studio'
            canvas = f'{base}/api/agent/canvases/{project_id}'
            module_path = {
                'canvas': canvas, 'script': f'{studio}/scripts/{project_id}',
                'novel': f'{studio}/novels/{project_id}', 'music': f'{studio}/music/{project_id}',
                'article': f'{studio}/articles/{project_id}', 'hypit': f'{studio}/hypit/projects/{project_id}',
                'motion': f'{studio}/motion/projects/{project_id}',
                'live2d': f'{studio}/live2d/{project_id}',
            }[module]
            read, write = {
                'canvas': ('/nodes', 'POST /commands'), 'script': ('', 'POST /commands'),
                'novel': ('/manifest', 'POST /commands'), 'music': ('', 'PUT'),
                'article': ('/versions', 'PUT'), 'hypit': ('/files', 'PUT /files'),
                'motion': ('/workspace', 'PUT /brief'),
                'live2d': ('', 'PUT'),
            }[module]
            method, _, path = write.partition(' ')
            routes = {'read': f'GET {module_path}{read}', 'write': f'{method} {module_path}{path}',
                      'guide': f'{studio}/projects/{project_id}/connection.md?module={module}&lang={language}'}
            refs = f'{studio}/project-media/{module}/{project_id}/canvas-references'
            routes.update(resolve_canvas_media=f'POST {refs}/resolve', link_canvas_media=f'PUT {refs}',
                          project_media=f'GET {studio}/project-media?module={module}&project_id={project_id}')
            if module == 'canvas':
                routes['read_nodes'] = f'POST {canvas}/nodes/query'
                routes['command_receipt'] = f'GET {canvas}/commands/{{command_id}}'
            if module == 'script':
                routes['production_assets'] = f'GET {module_path}/production-assets'
                routes['production_parts'] = f'GET {module_path}/production-parts'
            if module == 'music':
                routes.update(timed_lyrics=f'GET {module_path}/timed-lyrics',
                              mv_plans=f'GET {module_path}/mv-plans',
                              mv_commands=f'POST {module_path}/mv-commands',
                              mv_guide=f'{studio}/modules/music/mv.md?lang={language}')
            result = {**snapshot, 'routes': routes,
                      'instruction': ('Read the relevant guide before an unfamiliar edit or generation. Compare affected '
                                      'fields against your baseline and use the documented revision or hash guard.'
                                      if language == 'en' else '首次使用某项修改或生成操作时，读取对应接入说明；写前核对目标字段，带上该操作要求的修订号或摘要。')}
            if module == 'motion':
                preferences_url = f'{studio}/motion/library/preferences'
                routes['preferences'] = preferences_url
                routes['reference_state'] = f'{studio}/motion/library/state'
                if read_motion_preferences is not None:
                    prompt = ''
                    try:
                        prompt = read_motion_preferences().get('preference_prompt', '')
                    except Exception as exc:
                        LOGGER.warning('Motion preferences could not be read for agent-context (%s)', type(exc).__name__)
                    result['motion_preferences'] = {
                        'preference_prompt': prompt if isinstance(prompt, str) else '',
                        'default_apply': True,
                        'read_url': preferences_url,
                        'update_url': preferences_url,
                    }
                result['instruction'] += (
                    ' Before making any animation, you must read and apply motion_preferences.preference_prompt '
                    'by default unless the user explicitly overrides it for this project. If the prompt is missing or '
                    'empty here, GET routes.preferences to check the latest text.'
                    if language == 'en' else
                    ' 制作任何动画前，默认必须读取并遵循 motion_preferences.preference_prompt，'
                    '除非用户明确为本片指定其他风格。若此处未提供提示词或提示词为空，先 GET routes.preferences 核对最新全文。'
                )
                result['instruction'] += ' ' + MOTION_PROGRESS_INSTRUCTION[language]
            return result

    @router.get('/projects/{project_id}/connection.md')
    async def connection_document(project_id: str, request: Request, module: str = 'canvas', lang: str = 'zh'):
        project = await lookup_project(project_id, module)
        base = str(request.base_url).rstrip('/')
        language = 'en' if lang.startswith('en') else 'zh'
        identity = studio_module_identity(module)
        name = json.dumps(project.get('name') or project.get('title') or project_id, ensure_ascii=False)
        intake = project_read_guide(module, project_id, base, language, compact=read_snapshot is not None)
        if read_snapshot is not None:
            if module in {'script', 'novel'}:
                intake += ('For related edits use one batch command with args.operations, a request_id, and expected_revision.\n'
                           if language == 'en' else '多项相关修改优先用一条 batch 命令，以 args.operations 按序提交，带上 request_id 和 expected_revision。\n')
            if module == 'canvas':
                intake += canvas_batch_guide(base, project_id, language)
        if module == 'script':
            intake += (
                "### 剧作、视频分段与画布移交\n\n"
                "1. 先读全剧创作说明、拟续写的集场和必要的前情。用户已经要求写戏或改稿时，调用 laohu-script，按集、场写入正文。沿用已确认的人物底色、性格、关系、故事背景和跨集规则。只有用户明确确认新的长期设定后才更新创作说明。\n"
                "2. 用户明确要求准备制片时，调用 laohu-video 的 laohu-video-planning。单段时长上限 U 以用户在对话中的要求为准。未指定时直接按每段最多 30 秒规划，无需追问。逐字核算对白和并行事件，保留原文顺序，给出自然估时区间、保守上界和段尾接续。上界超过 U 时调整边界。\n"
                f"3. 用 GET {base}/api/studio/scripts/{project_id}/production-parts 读现有方案，经 set_production_parts 提交完整单集分段。source_spans 使用各场 body_markdown 的 Unicode 码点半开区间和 content_sha256。提交 args 含 episode_id 和完整 parts 数组。每项给 part_code、part_title、target_cap_sec、estimate_min_sec、estimate_max_sec、upper_bound_sec、design_note 及 source_spans；重排或改标题时保留已有 id。source_spans 每项填 scene_id、start、end、scene_sha256；相邻短场可合并，长场可在自然气口拆开。状态 needs_recheck 时回到源场复核。用户审阅后用 scope.type=parts 和所选 ID 导入普通画布。\n"
                f"4. 用户要求继续制片时，定位用户指定或刚导入的画布 ID，直接读取 {base}/api/studio/projects/{{canvas_id}}/connection.md?module=canvas&lang=zh 的画布契约。按 P 检查已有母资产、提示词和进度，复用共享素材。只有得到生成授权后才运行模型。\n\n"
                if language == 'zh' else
                "### Screenplay, production parts and canvas handoff\n\n"
                f"Read the project-wide creative notes, the target episode and scenes, and the preceding story first. On request, write or revise scenes with laohu-script while respecting established characters, relationships, story background, and continuity rules. Update creative notes only for lasting changes explicitly confirmed by the user. After approval, use laohu-video and laohu-video-planning for verbatim timing and parallel events. Use the per-part duration limit from the user’s request. If omitted, plan for at most 30 seconds per part without asking. Preserve dialogue order and record natural estimates, conservative upper bounds, and transitions. Read GET {base}/api/studio/scripts/{project_id}/production-parts. Submit the episode track with set_production_parts using Unicode code-point half-open source_spans and each scene content_sha256. Submit args.episode_id and the complete parts list. Each item has part_code, part_title, target_cap_sec, estimate_min_sec, estimate_max_sec, upper_bound_sec, design_note and source_spans (scene_id, start, end, scene_sha256). Keep existing IDs when renaming or reordering. Adjacent scenes may share a part and one long scene may span several parts. For legacy segments use update_segment_meta with video_meta and an adjacent merge_group. Review needs_recheck parts against the source, then import selected IDs with scope.type=parts.\n"
                f"For production, resolve the requested or just-imported canvas ID and read {base}/api/studio/projects/{{canvas_id}}/connection.md?module=canvas&lang=en directly. Review master assets, prompts, and progress for the selected parts. Reuse shared assets and run models only after the user authorizes generation.\n\n")
            script_root = f"{base}/api/studio/scripts/{project_id}"
            intake += (
                "### 填写资产和视频提示词\n\n"
                f"例如用户要求「给旧戏票写图片提示词，再给第二集 P01 写视频提示词」。先 GET {script_root}/production-assets 读取 assets 的 id、category、name、body_markdown，再 GET {script_root}/production-parts 定位对应集及其 parts。每集用 P01、P02… 作 part_code 和显示标题。part_title 保存段名，design_note 说明本段作用或合并理由，source_spans 定位原场和原文范围。\n"
                '通过本项目 POST commands 写入。新增资产用 save_asset_prompt，args 示例 {"client_ref":"ticket","name":"旧戏票","category":"prop","body_markdown":"泛黄纸票，右角有半枚褪色印章。"}。可从回执 created_ids.ticket 取得新 ID。分类 category 取 character（人物）、scene（场景）、prop（道具）、state（状态，如受伤后的同一角色）、voice（音色，如旁白的声音特点）、video（视频，如可复用的片头镜头）。音色与视频资产按名称保存文本；为某个 P 分段写视频提示词时使用下面的分段命令。旧资产为 null 时表示待分类。改分类沿用原 asset_id，并带上已核对的 name 和 body_markdown；修改时省略 category 保留原分类。移除资产用 archive_asset_prompt，args 为 {asset_id}。\n'
                '同一集每个分段只有一条视频提示词。先按集和 part_code 找到真实 episode_id、part_id（parts 中的 id），核对 body_markdown 和现有 video_prompt。用 set_video_prompt 写 {episode_id,part_id,body_markdown}。body_markdown 保存完整正式提示词，含基础设定、场景与画面内容。创作说明另填可选 prompt_note，读取 video_prompt_note；省略保留，空串清空对应字段。建议时长取该分段已核对的 estimate_min_sec 至 estimate_max_sec。分段改号仍用原 ID。video_prompt_needs_review 为 true 时先核对改动后的原文。两项同时填写可用 batch，带本次读取的 expected_revision 与唯一 request_id；409 时重读对照，回执未知按原 ID 查询。上述写入只保存本作品的文字。\n'
                '视频分段、资产、视频提示词三个页面直接显示可修改的正文。Agent 维护目录、说明和引用关系。分段的 body_markdown 为来源原文，working_body_markdown 为当前制作用稿；明确改本段用稿时用 set_part_working_text 写 {episode_id,part_id,body_markdown}。画布的受信导入仍以原剧本范围为准。资产顶部可复制提示词，移除按用户指令走 archive_asset_prompt。视频提示词的说明和建议时长分别显示；引用区按编号显示资产名称按钮，按 asset_id 跳至资产正文。手动编辑正式提示词只写 body_markdown。\n'
                '每个分段的资产引用单独填在 set_video_prompt 的 asset_refs 数组。先从 production-parts.reference_assets 取本作品的真实 id、name 和 media_type。若人物资产名为“小红”，正式提示词可写“图片1中的人物回头”，对照填 {"media_type":"image","slot":1,"asset_id":"<小红的实际资产ID>"}。image、audio、video 各自从 1 编号，同一分段内同类型槽位唯一；连线时按同类型编号排列。音色用 audio，视频资产用 video，人物、场景、道具、状态用 image。读取 parts[].asset_refs 可见当前名称 name 和状态 status；unavailable 或 category_changed 需复核。省略 asset_refs 保留原对照，[] 清空，传数组则整组替换；只写 media_type、slot、asset_id。旧提示词仅有编号时先核实对应资产，不按资产目录次序猜测。\n'
                if language == 'zh' else
                "### Asset prompts and video prompts\n\n"
                f"For example, to describe an old ticket and write a video prompt for episode 2, P01, GET {script_root}/production-assets for assets (id, category, name, body_markdown), and GET {script_root}/production-parts for episodes and parts. Use P01, P02, etc. as part_code within each episode. Keep the descriptive name in part_title, the purpose or merge rationale in design_note, and original scene ranges in source_spans.\n"
                'POST commands using save_asset_prompt with {"client_ref":"ticket","name":"Old ticket","category":"prop","body_markdown":"Yellow paper, half a faded stamp in the right corner."}. Read created_ids.ticket. Set category to character, scene, prop, state, voice (e.g. a narrator’s vocal qualities), or video (e.g. a reusable opening shot). Voice and video assets store named text prompts. Use set_video_prompt for a specific production part. A null category means unclassified. To reclassify, send the original asset_id, verified name and body_markdown, and the new category. Omitting category on update preserves it. To remove, use archive_asset_prompt with {asset_id}. Locate the episode ID and part ID by episode and part_code. Read the source body_markdown and current video_prompt. Use set_video_prompt with {episode_id,part_id,body_markdown}. Keep the entire generation prompt together in body_markdown. Store explanations in optional prompt_note (read as video_prompt_note). Omission preserves notes and an empty string clears the corresponding field. Suggested duration comes from the part’s current estimate_min_sec and estimate_max_sec. One prompt belongs to each stable part, including after renumbering. If video_prompt_needs_review is true, check the current source. Use batch for related writes, with the revision read as expected_revision and one request_id. Reread after 409 and recover an uncertain receipt by its original ID. These commands save text in the script project.\n'
                'All three production views allow inline edits to the text. The Agent manages the outline, notes and references. Read working_body_markdown for the part working text and body_markdown for the verbatim source. Use set_part_working_text with episode_id, part_id and body_markdown for working-text edits. Trusted canvas imports still use the source spans. Asset names in a prompt reference link to the exact asset by ID. The Copy button copies the current text.\n'
                'Set asset_refs on each set_video_prompt command. Read real IDs and names from production-parts.reference_assets. For a character named Xiaohong, use 图片1 in the prompt and {"media_type":"image","slot":1,"asset_id":"<actual asset ID>"} in asset_refs. Number image, audio (voice) and video inputs separately from 1 and connect each type in slot order. Read parts[].asset_refs for the current name and status; review unavailable or category_changed entries. Omit asset_refs to preserve, send [] to clear, or replace the array with media_type, slot and asset_id per entry. Verify older unmapped references against actual assets.\n')
        elif module == 'canvas':
            intake += (
                """### 剧本画布默认排版

每次接手或继续整理剧本画布，先看关联的剧本项目、节点目录及 production_status。新导入的完整剧本放在最左侧，分段依 P 编号自上而下排成一列，完整剧本对齐这一列的中点。资产在分段右侧按以下名称分组，按分段列总高度给有内容的组均分空间。

- 场景资产：地点、空间结构与基础光线，例如「SCN-002 · 羊村小院」。
- 人物资产：角色的稳定外形、比例和服装，例如「CHR-003 · 大小姐」。
- 道具资产：角色持握、穿戴或交接的物件，例如「PRP-002 · 瓜皮帽」。
- 状态资产：同一人物、场景或道具在特定时段的变化。沿用母资产编号并标出状态，例如「SCN-002-V1 · 小院午后」。

同一资产的多张参考图横排在对应生图节点正上方。保留原节点编号和同源素材身份，共用同一素材时沿用其已有节点或 duplicate_node 同源视图。story 虚线标示创作关系，可连接分组。参考图用 input 实线直连使用它的生图节点；制作某段视频时，把该段实际使用的每张资产图分别用 input 实线连入该段的视频节点。组内和跨组的实线都显示到具体节点。排版保留原文、提示词和连线。以后收到外部技能交付的内容时，生图提示词填入对应生图节点，视频提示词填入「P编号 · 段名 · 视频」节点，对齐该段最右侧。按实际使用的素材逐一连线，并在提示词中使用对应的原生 @ 引用。仅整理布局时不创建视频节点、不编写提示词、不运行模型。

手动整理时拖顶部组名栏移动整组，拖组内空白平移画布。节点方框外的名称和编号只供查看，拖动时以鼠标下方的组名栏、画布或节点方框为准。精确定位用 arrange，传 positions（节点 ID 到 [x,y] 的映射）。用 group_nodes 的 title 和 node_ids 标出组名和成员，整理已有组时传 group_id 保留组编号，bounds 可指定包含全部成员的 [x,y,w,h]。每次修改带 expected_canvas_revision，保存后核对名称、成员、坐标及原有连线。

""" if language == 'zh' else """### Default screenplay canvas layout

Use this layout whenever an Agent starts or resumes work on a screenplay canvas. Read the linked script, node catalog and production_status. Place the full script on the left, centered beside a single column of P segments in order. Divide the height of that column evenly among the populated asset groups on the right.

- Scene assets (SCN): locations, spatial structure and base lighting.
- Character assets (CHR): each character’s stable appearance, proportions and costume.
- Prop assets (PRP): items carried, worn or handed between characters.
- State assets: a change to a scene, character or prop at a specific time. Retain the base code and add a variant name.

Line up reference images side by side above their image generator. Keep node numbers, existing prompts, connections and shared identities. Reuse the same asset or a duplicate_node view. A dashed story edge shows a creative relationship and may connect to a group. Connect each reference image directly to its image generator with a solid input edge. For each video segment, connect every asset image used in that segment directly to its video node. Solid edges show their actual endpoints within and across groups. When an external skill supplies prompts, place image prompts on image execution nodes and video prompts in “P code · segment title · Video” nodes aligned on the far right. Wire each used asset and bind its native @ mention. Layout alone does not create video nodes, write prompts or run models.

Drag the group title bar to move the group and its members. Drag empty space inside it to pan the canvas. Node names and numbers above the cards are display labels. A drag there acts on the bar, canvas or card underneath. Use arrange with positions mapping node IDs to [x,y]. Use group_nodes with title and node_ids, passing group_id to retain an existing group identity. Optional bounds [x,y,w,h] must contain every member. Guard each write with expected_canvas_revision and verify group titles, membership, positions and existing edges after saving.

""")
            for source_id in project.get('script_project_ids', []):
                label = 'Linked script project' if language == 'en' else '关联的短剧创作项目'
                intake += f'{label} · [{source_id}]({base}/api/studio/projects/{source_id}?module=script)\n\n'
        common = f'模块：{identity.label_zh}（{module}）；项目 ID：{project_id}；项目名称：{name}。\n\n' + intake
        if module == 'canvas':
            common += (f'能力和操作：{base}/api/agent/capabilities\n完整说明：{base}/api/agent/guide\n'
                       f'节点目录：{base}/api/agent/canvases/{project_id}/nodes\n'
                       f'节点内容：{base}/api/agent/canvases/{project_id}/nodes/{{node_id}}\n'
                       f'命令：POST {base}/api/agent/canvases/{project_id}/commands，'
                       'JSON 为 {request_id, action, args}。先读取现有节点和修订号再修改；'
                       '用回执 id 查询 commands/{command_id}；request_id 是提交时的幂等标识。未收到 id 时，先 GET 同一画布的 commands 列表，按 request_id 找原回执。\n')
            common += ('页面只是展示，同项目允许多开或全部关闭，服务端保存与任务继续有效。'
                       '使用 node_number 指定稳定节点编号；不要根据数组位置推算。'
                       f'生成后通过 GET {base}/api/studio/tasks/{{task_id}} 查询实际任务。\n')
        elif module == 'live2d':
            common += live2d_project_guide(base, project_id, False)
        elif module == 'motion':
            common += motion_project_guide(base, project_id, 'zh')
        elif module == 'hypit':
            endpoint = f'{base}/api/studio/hypit/projects/{project_id}'
            common += (f'使用工作台已有视频克隆原生工程，不另建替代工程、另装程序或独立 Studio。\n'
                       f'运行环境检查：{base}/api/studio/hypit/runtime\n'
                       f'文件列表：GET {endpoint}/files；读取文件增加 ?path=相对路径。\n'
                       f'写文件：PUT {endpoint}/files，JSON {{path,content,expected_sha256}}；'
                       '新文件 expected_sha256 为空，旧文件使用读取返回的哈希；409 时重新读取合并。\n'
                       f'操作：POST {endpoint}/operations，JSON {{request_id,operation,source,build_id}}。'
                       'operation 支持 check、plan、build、builds、history、status、cancel、inspect、'
                       'runtime-init、runtime-up、runtime-status；不要把准备与生成混在一起。\n'
                       f'查询原操作：GET {endpoint}/operations/{{request_id}}。\n'
                       f'打开原生预览：POST {endpoint}/studio，JSON {{source:"main.svrun"}}。'
                       '使用当前工作台项目页展示，不额外创建脱离项目管理的制作界面。\n'
                       '原生评论在工程 FEEDBACK.json，保留 Run 对应关系。工程删除不删除素材。'
                       '普通文件读写不能移动结果仓库，也不接受绝对路径。\n')
        elif module == 'article':
            article_url = f'{base}/api/studio/articles/{project_id}'
            common += ('文章卡片、列表与改名复用工作台项目目录。先读取当前服务 OpenAPI 并按实际路由操作；不得猜接口、直接写文件或绕过工作台读取密钥/磁盘。\n'
                       f'模板目录：GET {base}/api/studio/articles/templates，返回 templates 与 catalog_fingerprint；按条目的 id、name、description、preview_url 展示主题和示例。预览示例仅供浏览，不是当前文章正文。用户选择主题时，在文章 PUT 中提交 selected_theme_id 和 expected_revision，并使用模板目录返回的 catalog_fingerprint 填 expected_catalog_fingerprint；只有文章记录中实际保存且有效的 variants 才能复制或导出。缺少有效版本时，仅在用户明确要求排版后才按所选主题生成并保存正文版本。\n'
                       f'文章：GET {article_url}；使用返回的 spoken_summary、spoken_platform_titles、spoken_text、spoken_voice_text、title、source_markdown、source_sha256、revision、catalog_fingerprint、selected_theme_id、variants、title_variants、selected_title_variant_id、cover_variants、selected_cover_variant_id 与 media_refs。source_sha256 是服务端对当前完整标题和 Markdown 正文计算的指纹，不自行猜算法。\n'
                       '文章有三类独立历史：title_variants 保存标题版本；cover_variants 保存封面图片引用；variants 按主题保存真实 HTML 正文片段。标题/正文来源及各历史均留在同一文章 revision 下。标题版本按备选标题与当前 Markdown 的指纹校验；正文变化会让基于旧正文的标题版本失配。HTML 来源指纹记录保存时的标题和正文；后续单独修改标题或源稿不会让安全可读的已采用 HTML 失效，也不自动重排。旧历史保留且不改绑来源指纹；旧封面保留其来源指纹和共享素材身份，不复制媒体文件。工作台的六个 gallery 是带来源说明的预览示例，不是可直接提交的文章，也不包含排版 Skill。\n'
                       f'PUT {article_url} 必须带 expected_revision；可按需提交 spoken_summary、spoken_platform_titles、spoken_text 或 spoken_voice_text、title、source_markdown、title_variants、selected_title_variant_id、cover_variants、selected_cover_variant_id、selected_theme_id、variants、media_refs。标题历史项形如 {{id:{{title,source_sha256}}}}，封面历史项引用一个 asset_id 或 result_id，主题版本项形如 {{theme_id:{{body_html,source_sha256?}}}}；需要时用 GET 响应的 catalog_fingerprint 填 expected_catalog_fingerprint。主题项 source_sha256 可省略：原文标题和 Markdown 不变时可使用 GET 的当前 source_sha256；同一次 PUT 原子更新标题/Markdown并提交新 HTML 时不要带旧 source_sha256，让服务端按本次内容计算并绑定，不猜算法或复用旧哈希。服务端校验引用和 HTML；同一历史 ID 不可被另一内容覆盖。409 时重读 current article/revision，合并后再写，绝不以旧 revision 覆盖。\n'
                       '文章页只列出 variants 中真实保存过的主题版本，不读取主题目录来展示空白占位。历史 HTML 可明确标记后预览；只有 valid=true 的已采用 HTML 才能复制或导出；source_matches/catalog_matches 是来源记录，不是独立标题或源稿改动后禁用已保存 HTML 的理由。选择历史主题只保存 selected_theme_id，不得覆盖 source_markdown。用户明确要求完整创作公众号文章时，采用用户指定主题；未指定时默认 moyu-green，并在一次 revision 保护的 PUT 中提交完整创作结果：标题、封面版本及其共享素材引用和选中 ID、完整 Markdown、该主题的真实 HTML 片段与 selected_theme_id。用户明确只要求排版时，仅保存所选主题的真实 HTML 和 selected_theme_id，沿用现有标题、封面与 Markdown；不得因排版而生成或覆盖这些字段。用户只要求修改标题/原文时只写对应字段，不顺带创作排版；接入、读取或查看历史也不触发新内容/版本。按 `/laohu` 查找适用创作能力仅限用户明确要求相关创作时；保留来源内容、段落顺序和真实引用，不伪造素材或结论；预览/复制不等于微信后台验收，也不发布。\n'
                       f'正式正文版本：公众号文章提供 HTML 排版预览与正文对比，不展示 Markdown 原文或其版本管理。source_markdown 仍是内部创作源稿；源稿保存、标题/封面变化、主题选择、读取和回溯均不创建新的正式 HTML 版本。先 GET {article_url} 与 GET {article_url}/versions，再按需要 GET {article_url}/versions/body/{{version_id}} 读取真实历史 HTML；使用响应的稳定 id，不从 V1/V2 标签推断 ID。正文历史只登记含真实 HTML 的不同排版内容，相同 HTML 排版内容复用已有版本；不得靠换 ID、时间或来源指纹制造重复版本。\n'
                       '正式提交：先在当前对话中完成源稿、优化、排版和自查；过程稿、占位 HTML、半成品和内部文件不得提交到 variants。用户要求的完整结果准备完成后，用一次带 expected_revision 的 PUT 保存真实最终 HTML（完整创作可同时写标题、源稿、封面引用）；不要逐段提交或反复保存同一 HTML。服务端校验并登记共享 HTML 结果，不会在读取时自动从 Markdown 生成排版。后续仅保存源稿不能宣称 HTML 已更新；需要重新排版时另按用户要求完成最终 HTML 后提交。\n'
                       f'采用已有正文版本：POST {article_url}/versions/body/{{version_id}}/restore，JSON {{expected_revision,body_view:"preview"}}，仅恢复 HTML 排版，保留标题、封面和内部 Markdown；历史选择不新建内容版本。读取或选择历史时，正文对比只 GET 版本详情并把安全 HTML 放入目标栏，不调用 restore、PUT 或生成。用户明确双击已有文字叶片编辑时，使用 PUT {article_url}/versions/body/{{version_id}} 携带 expected_revision、theme_id、expected_html_sha256、完整 body_html 与 client_operation_id 原位保存，保持原版本 ID/V 不新建版本；离开文字或失焦自动保存，同版两栏同步、异版隔离。网络回执不确定时用同一操作 ID 和原载荷恢复；409 保留草稿，查看服务器版本、恢复草稿或明确确认应用之前不得覆盖服务器内容。\n'
                       '实际文章素材必须使用共享素材/结果库和稳定 asset_id/result_id。文章服务会将通过安全校验的 PNG/JPEG/WebP/GIF/AVIF 栅格 data:image 按内容哈希登记为共享图片结果并加入 media_refs；不会自动抓取任意 HTTPS 图片。外链图先通过共享上传/导入获得稳定 ID，再在 media_refs 中保留引用；正文中的字节或 URL 本身不等于素材已入库。\n'
                       '公众号正文配图优先在 img.src 使用共享接口返回的图片地址（同源受管地址写成完整 HTTP(S) 地址），并在 media_refs 记录对应 asset_id 或 result_id。保留清晰原图供预览和导出。工作台「复制正文」会在剪贴板副本中将超过 1 MiB 的内嵌或受管静态 PNG/JPEG 压至单张 1 MiB 以内。Agent 自行准备粘贴用 HTML 时也采用这一目标，检查图中文字可读性和透明背景。动图保留动画，微信拒收时可在编辑器中上传原文件。1 MiB 是工作台的兼容目标，微信草稿保存结果须在微信端核实。\n'
                       '两个板块共用左侧的正文版本列表和当前 body_version_id。选择 V2，两边都读取 V2。制作公众号排版时，用所选主题将段落、原有小标题和重点做成可粘贴的内联 HTML；念词相同，朗读用的重音括号、停顿和语调符号只放在 spoken_text。排版预览、复制和导出均取同版 body_html；朗读模式使用 spoken_text，AI 配音或声音克隆的实际朗读字段使用 spoken_voice_text，音色和参考音频按所选模型 Schema 提交。配音净稿省去重音括号、停顿斜杠及 ↗ ↘ ↑ ↓ 语调提示。读取历史时，GET 该正文版本详情，按主题读取 snapshot.layouts 项的 body_html、spoken_text 与 spoken_voice_text。\n'
                       '创作完整口播稿或一组平台标题时，为涉及的平台默认各写三条独立候选，用户指定数量优先。带 expected_revision 的同一次 PUT 用 spoken_platform_title_candidates 提交，例如 {"douyin":["标题甲","标题乙","标题丙"]}。候选追加到 spoken_platform_title_history，用户可在平台标题下拉中查看和采用。仅在用户指定采用某条时更新 spoken_platform_titles。\n'
                       '例如用户说“把这一版标出口播重音”，先读取当前正文，用 expected_revision 和带标注的 spoken_text 提交 PUT。只改标注沿用当前正文版本；改念词会同步正式 HTML，变化后的排版按已有 HTML 历史规则保存。编辑净稿提交完整 spoken_voice_text，服务端保留仍对应原词句的标注。一笔请求只提交一种口播正文；若同时提交所选主题的 HTML，两者的文字须一致。公众号发布标题用 title，口播简介用 spoken_summary，可保存多行文字。spoken_title 是旧版兼容字段。各平台标题用 spoken_platform_titles，按需传入 douyin（抖音）、bilibili（B站）、wechat_channels（视频号）、xiaohongshu（小红书）、youtube（YouTube）。只更新传入的平台，空字符串清空对应标题，各平台历史从 spoken_platform_title_history 读取。\n'
                       '封面按发布用途分别保存。公众号默认 21:9，使用 cover_variants 和 selected_cover_variant_id。用户要求制作口播封面且没有指定尺寸时，默认分别制作 3:4、4:3、16:9 三张；若指定其中一种尺寸，只制作指定尺寸。每种比例独立选择素材，PUT 的 spoken_cover_variants 条目含 ratio、稳定 id 和 asset_id 或 result_id，selected_spoken_covers 按比例指向该素材条目的 id，例如 {"3:4":"portrait"}。生成时使用 purpose=cover、slot=image，每个尺寸携带独立操作 ID 和对应的 spoken_cover_ratio；公众号省略此字段。整套任务完成后逐比例核对返回的封面引用；只在该比例的原选择未被用户改动时，用最新 revision 采用对应结果。普通生图节点省略尺寸时按该用途填默认宽高比；动态应用或工作流须核对实际 Schema，把宽高比或宽高填写到对应字段。只在用户要求制作时提交任务，读取、切换版本或登记已有封面不生成图片。\n'
                       f'文章配置图：GET /api/studio/articles/settings-canvas；重置：POST /api/studio/articles/settings-canvas/reset；Agent 命令：POST /api/agent/canvases/article-settings/commands。只有当前 OpenAPI 列出后才调用；配置图 ID 固定为 article-settings，与视频克隆设置图分开，使用共享画布节点、模型预检、任务与结果收集，不保存第二套生成链。重置只清空该配置图，不删除文章正文、标题/封面/排版历史、共享素材或既有任务/结果。普通配置图 run_node 记录为画布任务；要把生成结果关联到文章，必须使用下面的文章 generations 接口，不能把普通画布运行描述为已自动写入文章历史。\n'
                       f'生成：POST /api/studio/articles/{project_id}/generations，JSON {{purpose,slot,output_node_id,client_operation_id,request,base_revision?}}；purpose 为 cover、illustration 或 knowledge，slot 为 text/image/video/audio/music/voice，cover 必须使用 image。request 承载共享执行器支持的本次提示、参数和输入；base_revision 可用来拒绝过期文章。服务端接受时固定文章 revision/source_sha256 与配置图/任务快照。响应读取 generation.run_id 后，以 GET /api/studio/articles/{project_id}/generations/{{run_id}} 查询原任务。\n'
                       '普通生成成功只会把实际收集到的受管媒体引用追加到 media_refs；公众号封面同时写入 cover_variants，口播封面写入 spoken_cover_variants，若接受时的文章 revision 和来源指纹仍是当前版本才自动选中。标题和正文 HTML 不会由文本/媒体任务自动改写，标题/正文版本须由用户要求的内容工作经上述 PUT 保存。若文章在任务期间更新，旧生成结果仍留作历史引用，不替换新版本的封面选择。\n'
                       '提交超时或刷新后，若已知 run_id 就查询原 generation；POST 受理不确定时先查原任务，仅真实接口保证幂等才用原 ID/载荷恢复，不换新 ID。queued/running 及状态查询错误均不创建新任务。原 generation 明确终态 failed（cancelled 不算）后，在同一剩余三次总预算内自动用新 operation ID 重试，不逐次询问；保留并复用原授权请求，旧任务和结果保留，新 ID 不重置预算。按文章契约核对实际可用的 article revision/source_sha256 与原请求/配置身份，不因个别字段未公开单独阻止重试；若无法保留/识别原请求，或可用证据显示 revision/配置冲突，停止并报告，不用当前草稿重建、不臆造私有快照接口。生成及所需的结果关联完成后结束恢复。成功任务若仅关联文章失败，查询同一 generation 重试关联，不重新提交模型。\n')
        elif module == 'script':
            script_url = f'{base}/api/studio/scripts/{project_id}'
            common += ('此项目保存集场正文、全剧创作说明、视频分段、具名资产的提示词和逐段视频提示词。普通画布承接媒体制作。连接、读取和保存不自动调用模型。先读取运行服务 OpenAPI；不得直接读写项目文件。\n'
                       f'Markdown 交换格式为 laohu-manuscript-v1：GET {script_url}/markdown 导出；通过 commands 的 action="import_markdown" 导入，args 为 {{body_markdown,replace}}，replace 必须是布尔值。使用标准 # {{集标题}} / ## {{场标题}}，标题可任意命名；正文小标题从 ### 开始。只有独立 --- 行是分段边界；使分隔线独占一行的一个 LF 属语法，额外空行保留在正文中。空项目传 replace:false，已有内容必须显式 replace:true；替换会归档旧树和正文引用并创建新 ID，不按标题匹配。原始规范化导入全文可用 source_sha256 从 {script_url}/markdown/history/{{source_sha256}} 读回。\n'
                       f'项目摘要：GET {script_url} 返回项目 revision、状态与目录，不返回全部正文。按需读取 {script_url}/view?scope=root|episode|scene|segment&node_id=...；根范围不需要 node_id，其他范围使用真实目录 ID。精确场次正文、哈希与码点分段：GET {script_url}/scenes/{{scene_id}}。历史列表：GET {script_url}/history?cursor=&limit=；历史完整草稿按列表中的 content_sha256 读取 {script_url}/history/{{content_sha256}}，该路由仅返回本项目 history 中登记过的草稿。正文块缺失或哈希错误时接口失败，不能用空正文替代。\n'
                       f'创作说明：GET {script_url}/view?scope=creative-notes 读取 blocks[0].body_markdown 和项目 revision。全剧共用，适合记录人物底色、性格、关系、故事背景、时间线和跨集规则。按用户确认写 action set_creative_notes，args 为 {{body_markdown}}；沿用项目 expected_revision 与 request_id。创作说明独立于正文、视频分段和画布导入。\n'
                       f'保存：POST {script_url}/commands，JSON {{request_id,expected_revision,action,args}}；查回执：GET {script_url}/commands/{{request_id}}。request_id 重试必须复用同一载荷；409 时重读并合并。动作有 import_markdown、set_draft、structure_draft、restore_draft、create_episode、create_scene、create_segment、update_scene、set_scene_segments、replace_segment_text、rename_item、reorder_items、delete_item、restore_item。restore_draft 的 args 必须是 {{source_sha256,replace_structured:true}}，source_sha256 必须来自本项目历史正文；它会将历史草稿设为当前草稿，并把当前结构化集/场/分段及其正文引用归档保留，不级联修改画布。每个动作及 batch 子操作的准确字段以 OpenAPI action discriminated union 为准，未知字段拒绝。start/end 是 Unicode 码点范围，不是 UTF-16 偏移。create_scene 即使正文为空也创建 0..0 空分段；create_segment 接受 {{scene_id,body_markdown,after_segment_id?,title?,client_ref?}}，正文可为空。update_scene 接受 {{scene_id,body_markdown}}，按独立 --- 重建分段；仅同位置且正文完全相同的旧段保留 ID。分段正文不能单独包含 ---。\n'
                       '剧本与画布之间的导入和修改由用户在 Agent 对话中发起。首次导入或补充新分段时，定位目标普通画布、查阅现有节点并按用户指定范围导入已保存的剧本快照。用户要求新建画布时才创建。\n'
                       f'POST {base}/api/agent/canvases/{{canvas_id}}/commands，JSON {{request_id,action:"import_script_segments",args:{{script_project_id:"{project_id}",source_revision,expected_canvas_revision,scope,mode}}}}。scope 可为 {{"type":"project"}}、{{"type":"episode","ids":[episode_id,...]}}、{{"type":"scene","ids":[scene_id,...]}} 、{{"type":"segments","ids":[segment_id,...]}} 或 {{"type":"parts","ids":[part_id,...]}}；所选整集/场范围内的场次必须已分段，segments 范围可按 ID 选段。若所选正文分段为空，接口返回 409 EMPTY_SCRIPT_SEGMENT；先在剧本补充正文，不跳过空段也不伪造进度。mode 为 append 或 new_snapshot；若已导入分段的源内容变化，append 返回 409，new_snapshot 保留旧节点并追加新来源快照。成功在一次保存中创建完整剧本文本节点、分段文本素材节点、story 连线、sourceRef 与创作进度登记；回执含 import_id、画布 revision、added_count、skipped_count 与节点 ID。相同 request_id/相同 args 可恢复持久回执；不得换 ID 重复导入。409 后重读源和目标 revision。仅当用户要求另存快照时使用 new_snapshot。\n'
                       f'在已导入的节点内改正文时，先读取 {base}/api/agent/canvases/{{canvas_id}}/nodes/{{node_id}}，核对节点 ID、sourceRef、当前正文和对话开始时的基线。用同一画布命令接口提交 update_node，args 只传 node_id、text、expected_canvas_revision 和 expected_revision（该节点 creationRevision）。原节点 ID、连线、旧正文历史和来源快照保留。改完后查询原命令并核对实际正文。若改动偏离原快照，在回执中说明。修改只作用于指定节点；用户另行要求时才修改剧本项目、其他节点或生成。\n')
        elif module == 'novel':
            novel_url = f'{base}/api/studio/novels/{project_id}'
            common += ('先读取运行服务 OpenAPI 与小说项目契约。小说项目管理卷章正文、设定库和用户明确记录的创作接续；连接、读取和保存不自动调用模型，用户明确要求优化时才使用下面的共享文本流程。设定是自由 Markdown，分类为人物、关系与势力、场景与地点、道具与资源、能力与规则、世界设定、事件与时间线，不是属性表单。story_version/story_anchor 表示故事阶段，edit_revision 表示同版本编辑修订，两者独立。\n'
                       f'Markdown 交换格式为 laohu-manuscript-v1：GET {novel_url}/markdown 导出；通过 commands 的 action="import_markdown" 导入，args 为 {{body_markdown,replace}}，replace 必须是布尔值。使用标准 # {{卷标题}} / ## {{章标题}}，标题可任意命名；正文小标题从 ### 开始。非空正文必须明确提供卷和章，不创建无卷结构；空卷、空章可保留。空项目传 replace:false，已有内容必须显式 replace:true；替换会归档旧目录与正文引用并创建新 ID，不按标题匹配。原始规范化导入全文可用 source_sha256 从 {novel_url}/markdown/history/{{source_sha256}} 读回。\n'
                       f'目录：GET {novel_url}；正文：GET {novel_url}/view?scope=root|volume|chapter&node_id=...；章节明细：GET {novel_url}/chapters/{{chapter_id}}?edit_revision=...。设定索引：GET {novel_url}/settings?category_id=&cursor=&limit=；条目/版本：GET {novel_url}/settings/{{entry_id}}?version_id=&edit_revision=；编辑历史：GET {novel_url}/settings/{{entry_id}}/revisions?version_id=...&cursor=&limit=。分页游标绑定项目 revision；写入后从第一页重读。设定归档后可用 restore_setting_entry 恢复；restore_setting_revision 会复制历史内容形成新 edit_revision，不删或移动旧历史。\n'
                           f'章纲与正文分开读取：GET {novel_url}/chapters/{{chapter_id}}/outline；省略 outline_revision 读当前版，传 ?outline_revision=N 读精确历史版。响应字段为 {{project_id,revision,parent_id,outline_revision,current_outline_revision,outline_sha256,outline_markdown,selected_revision}}，selected_revision 为 current 或 history；旧项目无字段时返回空章纲、revision 0、空哈希。章纲不是章节正文，不进入小说 Markdown 导出、正文指纹或正文统计。\n'
                       f'新对话先读 {novel_url}/manifest（紧凑卷章/设定目录、指纹、context_pins、创作接续入口、needs_review），再按需读 {novel_url}/context?chapter_id=...。context 只展开用户明确置顶与创作接续，并提供未排序候选索引；latest_version_id、版本号和章节顺序都不是适用性判断。必须依据当前场景和 story_anchor 判断。依赖指纹改变会标 needs_review，不会改正文；故事锚点引用的章节重排也会标记需复核，但不推断版本适用范围。全文检索：GET {novel_url}/search?q=...&scope=all|chapters|settings|handoff&cursor=&limit=&include_drafts=false；默认不搜索 draft 设定，明确传 include_drafts=true 才包含草稿。创作记录：GET {novel_url}/handoff?record_id=&edit_revision=；无记录时返回 {{exists:false,record:null}}，这是正常空结果，不要臆造此前聊天。\n'
                       f'保存：POST {novel_url}/commands，JSON {{request_id,expected_revision,action,args,expected_sources?}}；回执：GET {novel_url}/commands/{{request_id}}。set_chapter_outline 的 args 为 {{chapter_id,body_markdown}}，可单独提交或作为 batch 子操作；章纲保存与正文使用同一项目 expected_revision/request_id、revision 冲突与幂等回执，但有独立 outline_revision/history。add_setting_version 必须提交 based_on_version_id 和 expected_sources；expected_sources 项为 {{entry_id,version_id,content_sha256}} 并由服务端对照真实基线核验。basis_refs 使用 OpenAPI union：{{kind:"chapter",chapter_id,content_sha256}} 或 {{kind:"setting",entry_id,version_id,content_sha256}}。故事锚点 kind 为 baseline、unspecified、chapter_boundary（chapter_id/side）、event（真实时间线 entry_id/version_id/side，可选 chapter_id）。无须为 confirmed 编造具体时点。支持卷章 create/update/reorder/delete/restore、设定条目与分类 create/archive/restore、add/revise/restore setting version、设定状态/锚点、set_context_pins、update_handoff_record。准确动作参数以 OpenAPI discriminated union 为准；batch 每项仅 action,args 且不可嵌套，未知字段拒绝。相同 request_id 和完全相同载荷可恢复结果；同 ID 不同载荷、旧 project revision、失效 expected_sources 均返回 409。\n'
                       '仅在用户明确要求创作后写入正文。人物、关系与设定由用户和 Agent 沟通形成；空分类可继续为空。更新 Markdown 不自动改变故事阶段、确认状态、基线或依赖引用；这些要用独立明确动作。不要把原始 HTML/脚本当作可执行内容。\n')
        else:
            music_url = f'{base}/api/studio/music/{project_id}'
            common += ('歌曲项目、列表、改名和删除复用共享 StudioProjectStore；音乐内容与项目元数据分开按项目 ID 读取。先读取当前服务 OpenAPI 并按实际路由操作，不得猜接口、直接写文件或绕过工作台读取密钥/磁盘。连接、读取和保存都不自动创作或生成。\n'
                       f'歌曲内容：GET {music_url}；响应包含 revision、source_sha256、title、lyrics、controlled_lyrics、style_prompt、exclude_prompt、notes、cover_prompt、title_candidates、selected_title_candidate_id、score_refs、reference_audio_refs、audio_variants、cover_variants、selected_audio_variant_id、selected_cover_variant_id 和 mv_summary。source_versions 保留歌词/风格/说明等来源的不可变快照；source_sha256 是服务端指纹，不自行猜算法。\n'
                       '造梦技能字段映射中，lyrics 保存纯歌词，controlled_lyrics 保存嵌入演唱控制标注的歌词，style_prompt 保存不超过 1000 个 Unicode 码点的三段式 Style Prompt，exclude_prompt 保存可选的平台排除词，cover_prompt 保存 laohu-cover 用的封面提示词。\n'
                       f'下文包含 MV 制作和版本恢复操作。单独查阅可打开[音乐 MV 制作指南]({base}/api/studio/modules/music/mv.md?lang=zh)。\n'
                       f'保存：PUT {music_url}，必须携带 expected_revision。只提交要修改的歌曲字段；标题候选使用 title_candidates 与 selected_title_candidate_id，乐谱/参考音频用共享 asset_id 或 result_id 作为 score_refs/reference_audio_refs。乐谱格式限 abc、musicxml、midi，服务端会核对共享文件的名称、MIME 与实际内容。外部 Agent 添加现成作品时可提交 audio_refs/cover_refs，它们只接受可解析的共享素材/结果引用；run_id、来源快照和历史状态由服务端生成，不能伪造。409 时重新读取当前版本并合并，不能用旧 revision 覆盖。\n'
                       'audio_variants 和 cover_variants 保留不可变的结果版本与接受时的来源快照，包含标题、歌词、风格、备注、来源指纹和接受 revision。分别用 selected_audio_variant_id 和 selected_cover_variant_id 明确采用历史版本。timed_lyrics 按音频版本 ID 保存，时间单位为秒，行结构为 {start,end?,text}。媒体只引用共享结果 ID，不复制文件或暴露磁盘路径。\n'
                       f'直接编辑与版本：PUT {music_url} 携带 expected_revision，仅发送修改字段。自动保存使用 archive:false；结束编辑以 archive:true、archive_fields:["lyrics"] 归档。可归档的文字字段为 `title`, `lyrics`, `controlled_lyrics`, `style_prompt`, `exclude_prompt`, `notes`, `cover_prompt`，另可归档 `scores`，Agent 正式写入默认 archive:true。field_versions 是按字段去重的正式版本，source_versions 是旧完整快照，不能当独立字段历史恢复。POST {music_url}/versions/{{field}}/{{version_id}}/restore 携带 expected_revision 可恢复上述任一文字字段的历史版本。相同内容沿用已有版本。乐谱历史通过 selected_score_ref_id 选用。乐谱编辑通过 score_edit:{{reference_id,source}}；草稿保存在 score_drafts，归档产生新的共享文件引用并更新 selected_score_ref_id，失败保留草稿及 score_draft_error。生成前必须处理未归档乐谱草稿。ABC 复制和提交均使用原始文本，不从展示表格重建；YuE2 原生方言包含 Vocal/Ins 声部、节奏头、段落注释及和弦符号，任意 ABC 不等于已验证兼容，按模型当前官方契约校验。界面只编辑和管理结果，生成由用户明确要求后的 Agent 调用完成。\n'
                       f'音乐配置图：GET {base}/api/studio/music/settings-canvas；重置：POST {base}/api/studio/music/settings-canvas/reset；Agent 命令路由：POST {base}/api/agent/canvases/{{canvas_id}}/commands，canvas_id 固定为 music-settings。配置图与歌曲项目内容分开；它复用共享画布节点、模型启用清单、预检、任务和受管结果收集，不创建第二套凭据、模型目录或执行器。重置只清空配置图，不删除歌曲、版本、共享素材或已有任务/结果。\n'
                       f'明确要求生成歌曲时：POST {music_url}/generations，JSON {{purpose:"song",slot:"music",output_node_id,client_operation_id,request,base_revision?}}；封面使用 purpose:"cover" 与 slot:"image"。request 是本次用户输入，歌词、风格、参考音频及其他必要字段按当前共享节点/模型契约显式映射。服务端在接受时固定来源内容与配置图 revision 的私有快照。\n'
                       f'生成列表：GET {music_url}/generations；提交返回 run_id 后查询 GET {music_url}/generations/{{run_id}}。超时或重连后先查原 run_id；POST 受理不确定时仅真实接口保证幂等才用原 ID/载荷恢复，不换新 ID。queued/running、查询错误、cancelled 或用户取消均不新建任务。原 generation 明确终态 failed 后，在同一剩余三次总预算内自动用新 operation ID 重试，不逐次询问；保留并复用原授权请求、保留旧任务和结果，新 ID 不重置预算。按音乐契约核对实际可用的歌曲 revision/source 摘要与原请求/配置身份，不因字段未公开单独阻止；若无法保留/识别原请求，或可用证据显示 revision/配置冲突，停止并报告，不用当前歌词/配置草稿重建，也不臆造私有快照接口。生成及所需的结果关联完成后结束恢复。实际受管音频/图片结果关联失败时，查询同一任务重试关联，不重复调用模型。\n')
        if lang.startswith('en'):
            common = f'Module: {identity.label_en} ({module}). Project ID: {project_id}. Project name: {name}.\n\n' + intake
            if module == 'canvas':
                common += (f'Capabilities: {base}/api/agent/capabilities\nGuide: {base}/api/agent/guide\n'
                           f'Nodes: {base}/api/agent/canvases/{project_id}/nodes\n'
                           f'Node details: {base}/api/agent/canvases/{project_id}/nodes/{{node_id}}\n'
                           f'POST {base}/api/agent/canvases/{project_id}/commands with {{request_id, action, args}}. '
                           'Read the revision before editing; use node_number for stable visible numbers. '
                           'Query commands/{command_id} with the id returned in the receipt. If no receipt arrived, list commands on this canvas and match the submitted request_id. Reuse a request_id only for the exact payload. '
                           'Multiple editable tabs are allowed; saving and execution also work with all tabs closed.\n'
                           f'Task status: GET {base}/api/studio/tasks/{{task_id}}.\n')
            elif module == 'live2d':
                common += live2d_project_guide(base, project_id, True)
            elif module == 'motion':
                common += motion_project_guide(base, project_id, 'en')
            elif module == 'hypit':
                endpoint = f'{base}/api/studio/hypit/projects/{project_id}'
                common += ('Use the existing managed Video Cloning workspace and native Studio. Do not install another distribution or create a replacement workspace.\n'
                           f'Runtime: GET {base}/api/studio/hypit/runtime\n'
                           f'Files: GET {endpoint}/files; add ?path=relative-path to read one file.\n'
                           f'Write: PUT {endpoint}/files with {{path,content,expected_sha256}}. Use an empty hash for a new file; '
                           'use the returned hash for edits. On 409, reread and merge.\n'
                           f'Operations: POST {endpoint}/operations with {{request_id,operation,source,build_id}}. '
                           'Operations: check, plan, build, builds, history (source is output name), status, cancel, inspect, runtime-init, runtime-up, runtime-status. '
                           'Preparation must not imply generation.\n'
                           f'Operation status: GET {endpoint}/operations/{{request_id}}\n'
                           f'Native preview: POST {endpoint}/studio with {{source:"main.svrun"}}. Display in this project page.\n'
                           'Preserve native FEEDBACK.json and its Run references. Project deletion preserves generated media. '
                           'Use relative paths; do not move the managed result repository through file editing.\n')
            elif module == 'article':
                article_url = f'{base}/api/studio/articles/{project_id}'
                common += ('Article cards, listing, and rename use the shared project store. Read the running service OpenAPI first and follow its actual routes; never guess an endpoint, write files directly, or bypass the workbench to read keys or disk.\n'
                           f'Theme catalog: GET {base}/api/studio/articles/templates returns templates and catalog_fingerprint. Use each item’s id, name, description, and preview_url to present the themes and examples. Previews are for browsing, not the current article body. When the user selects a theme, submit selected_theme_id and expected_revision in the article PUT, and pass the catalog_fingerprint from the catalog response as expected_catalog_fingerprint. Only valid variants actually saved in the article may be copied or exported. If no valid version exists, create and save the selected layout only after the user explicitly asks for typesetting.\n'
                           f'Article: GET {article_url}; use its spoken_summary, spoken_platform_titles, spoken_text, spoken_voice_text, title, source_markdown, source_sha256, revision, catalog_fingerprint, selected_theme_id, variants, title_variants, selected_title_variant_id, cover_variants, selected_cover_variant_id, and media_refs. source_sha256 is the server fingerprint of the full current title and Markdown source; do not guess its algorithm.\n'
                           'The article keeps three separate histories in one revisioned record: title_variants, cover_variants, and actual HTML body variants keyed by theme. A title variant is checked against its own title plus the current Markdown, so other title alternatives can remain valid when only the selected title changes; changing the Markdown makes variants based on the old body mismatch. HTML source fingerprints record the title and source at save time; later independent title/source edits neither invalidate safe readable adopted HTML nor automatically re-typeset it. Preserve old history and its original fingerprints. Covers retain their source fingerprint and shared-media identity without copying files. Gallery pages are attributed preview examples, not submit-ready article variants or a bundled layout Skill.\n'
                           f'PUT {article_url} requires expected_revision. Optional fields include spoken_summary, spoken_platform_titles, spoken_text or spoken_voice_text, title, source_markdown, title_variants, selected_title_variant_id, cover_variants, selected_cover_variant_id, selected_theme_id, variants, media_refs, and expected_catalog_fingerprint (use catalog_fingerprint from GET). A title item is {{id:{{title,source_sha256}}}}, a cover references exactly one asset_id or result_id, and a theme body item is {{theme_id:{{body_html,source_sha256?}}}}. A theme item may omit source_sha256: for unchanged title/Markdown, use the current GET source_sha256 if supplied; when atomically updating title/Markdown and new HTML in one PUT, omit the old hash so the server binds the HTML to the resulting source. Never guess the hash or reuse an old one. The server checks references and HTML; an existing history ID cannot be overwritten with different content. On 409 reread current article/revision, merge changes, then write; never overwrite with an old revision.\n'
                           'The article page lists only theme variants actually saved in the record. A historical HTML body may be previewed when clearly labeled, but only adopted HTML with valid=true may be copied or exported. source_matches/catalog_matches describe provenance and do not disable saved HTML after independent title/source edits. Selecting a historical theme only saves selected_theme_id; never replace source_markdown. For complete creation explicitly requested by the user, use the user-selected theme or default to moyu-green, then save the complete result in one revision-protected PUT: title, cover variant and its shared asset/result reference plus selected ID, full Markdown source, actual HTML body for that theme, and selected_theme_id. If the user explicitly requests layout only, save only the selected theme’s actual HTML body and selected_theme_id, keeping the existing title, cover, and Markdown unchanged. If the user asks to edit only the title/source, write only the requested fields and do not create a layout. Connecting, reading, or viewing history never creates new content or variants. Use `/laohu` to discover an appropriate writing/layout capability only for explicitly requested work. Preserve source text, paragraph order, and real references. Preview/copy is not WeChat backend verification and does not publish.\n'
                           f'Final body versions: the WeChat section offers HTML layout preview and body comparison only, with no Markdown source or source-version management. source_markdown remains internal authoring input. Saving source, changing title/cover, selecting a theme, reading, or restoring does not create a new final HTML version. First GET {article_url} and GET {article_url}/versions; read actual historical HTML with GET {article_url}/versions/body/{{version_id}} as needed. Use returned stable IDs, never infer an ID from a V1/V2 label. Visible body history contains distinct saved HTML layouts only; identical HTML layout content reuses an existing version regardless of IDs, timestamps, or provenance changes.\n'
                           'Final submission: finish drafting, optimization, typesetting, and review in the current conversation first. Never submit process drafts, placeholder HTML, unfinished work, or internal files into variants. Once the requested final result is ready, save its real final HTML in one expected_revision-protected PUT (complete creation may include title, source, and shared cover references). Do not submit paragraph-by-paragraph or repeatedly save identical HTML. The server validates and registers the shared HTML result; reading does not automatically render Markdown into HTML. A later source-only save must not be described as updated HTML; submit a newly completed layout only when the user requests it.\n'
                           f'Adopt an existing body version: POST {article_url}/versions/body/{{version_id}}/restore with {{expected_revision,body_view:"preview"}}. This restores HTML only and preserves title, cover, and internal Markdown; selecting history creates no content version. When reading or selecting history, comparison only GETs the version details into the selected pane; it does not call restore, PUT, or generation. When the user explicitly double-clicks an existing text leaf to edit it, save in place with PUT {article_url}/versions/body/{{version_id}} and expected_revision, theme_id, expected_html_sha256, the complete body_html, and client_operation_id. Keep the existing version ID/V; do not create a new version. Blur saves automatically; panes showing the same version stay in sync and different versions remain isolated. Recover an uncertain receipt with the same operation ID and exact payload. On 409, preserve the draft and do not overwrite server content until the user explicitly views the server version, restores the draft, or confirms applying it.\n'
                           'Actual article media must use the shared material/result store and stable asset_id/result_id references. The article service registers accepted PNG/JPEG/WebP/GIF/AVIF raster data:image content by hash as a shared image result and adds its ID to media_refs. It does not fetch arbitrary HTTPS images; upload/import them through the shared media interface first, then preserve their stable IDs in media_refs. Embedded bytes or a URL alone do not count as shared-media registration.\n'
                           'For WeChat body images, use the shared image URL in img.src (use an absolute HTTP(S) URL for a managed same-origin image) and record its asset_id or result_id in media_refs. Preserve the original for preview and HTML export. Copy article optimizes embedded or managed static PNG/JPEG images over 1 MiB to at most 1 MiB each in the clipboard copy. Agents preparing paste-ready HTML directly should use the same target, checking text legibility and transparency. Keep animated images animated and upload the original in the WeChat editor if rejected. The size target is a studio compatibility setting. Verify draft saving in WeChat.\n'
                           'Both views use the same sidebar body history and adopted body_version_id. Selecting V2 uses V2 in both views. Typeset the shared wording into paragraphs, existing headings and emphasis using the selected theme and inline HTML styles. Reading cues belong in spoken_text. WeChat layout preview, rich copy and export all use that version’s body_html. Voice-over mode uses spoken_voice_text without emphasis brackets, pause slashes or ↗ ↘ ↑ ↓ pitch cues. Pass this clean text to the actual speech field for authorized voice-over or cloning. Read the matching snapshot.layouts entry of a historical version for body_html, spoken_text and spoken_voice_text.\n'
                           'For “mark the emphasis in this version”, GET the current body and PUT expected_revision with the annotated spoken_text. Cue-only edits keep the current body version. Wording edits also update the HTML and enter its existing version history. To edit the clean words, PUT the full spoken_voice_text; the server preserves cues on surviving words. Send one narration body field per write. When also supplying the selected HTML layout, its words must agree. Use title for WeChat and spoken_summary for the multiline synopsis. The legacy spoken_title is retained for compatibility. Patch individual spoken_platform_titles entries using douyin, bilibili, wechat_channels, xiaohongshu, or youtube. An empty string clears that platform. Read its history from spoken_platform_title_history.\n'
                           'When writing a complete narration or a group of platform titles, prepare three distinct options for each requested platform unless the user specifies a count. With expected_revision, send them once in spoken_platform_title_candidates, for example {"youtube":["Title A","Title B","Title C"]}. They are appended to spoken_platform_title_history and appear in each platform picker. Update spoken_platform_titles when the user chooses a title.\n'
                           'WeChat covers default to 21:9 and use cover_variants and selected_cover_variant_id. A request for narration covers with no size specified defaults to three images, 3:4, 4:3 and 16:9. Follow explicitly requested sizes. PUT spoken_cover_variants entries with ratio, a stable id and asset_id or result_id; selected_spoken_covers maps each ratio to its selected entry id. For approved cover generation use purpose=cover and slot=image, a separate operation ID and spoken_cover_ratio for each narration size. Omit the latter for WeChat. After a set completes, check each returned reference and adopt it using the latest revision only if the original selection for that ratio has not been changed by the user. Native image nodes default the aspect ratio for the destination. For dynamic workflows consult the actual schema and supply its ratio or dimension fields. Reading, selecting versions and registering existing media do not start generation.\n'
                           f'Article settings graph: GET /api/studio/articles/settings-canvas; reset: POST /api/studio/articles/settings-canvas/reset; Agent commands: POST /api/agent/canvases/article-settings/commands. Call them only when listed by the running service OpenAPI. Its ID is article-settings, separate from Video Cloning settings, and it reuses the shared canvas nodes, model preflight, task, and result collector. Reset clears only this configuration graph; it preserves article source, title/cover/layout histories, shared media, and existing tasks/results. An ordinary config-graph run_node is recorded as a canvas task; use the article generations API below for article association, and do not claim a direct canvas run automatically wrote article history.\n'
                           f'Generation: POST /api/studio/articles/{project_id}/generations with {{purpose,slot,output_node_id,client_operation_id,request,base_revision?}}. purpose is cover, illustration, or knowledge; slot is text/image/video/audio/music/voice, and cover requires image. request carries this task’s prompt, parameters, and inputs for the shared executor. The server captures the accepted article revision/source_sha256 and configuration/task snapshot. Read generation.run_id, then poll GET /api/studio/articles/{project_id}/generations/{{run_id}}.\n'
                           'On ordinary generation success, only collected managed-media references are appended to media_refs. A WeChat cover enters cover_variants and a narration cover enters spoken_cover_variants for its requested ratio. A cover is selected only while the accepted article revision and source hash remain current. Text generation does not rewrite the title or Markdown/HTML body; title/body variants are saved through PUT after the user requests that work. If the article changes while a task runs, the old output remains a historical media reference and does not replace the current cover selection.\n'
                           'After a timeout or refresh, query the known run_id. If POST acceptance is uncertain, query the original task; replay its exact request under the same ID only when the endpoint guarantees idempotency, never use a fresh ID for uncertainty. queued/running status and status-query errors do not start a new task. For the explicitly authorized article generation, a confirmed terminal `failed` status (not `cancelled`) automatically starts a fresh-ID retry within the same remaining three-attempt budget, without per-attempt confirmation; preserve and reuse the original request, keep old task/results, and do not reset the budget. Compare only article revision/source_sha256 and request/configuration identity fields available and applicable under the real contract; do not require absent metadata or invent a private-snapshot API. Stop if the original request cannot be retained/identified or available evidence shows a revision/configuration conflict. Recovery ends when the requested generation and any required result association are complete. If generation succeeded but article association failed, GET on that same generation retries association without submitting another model task.\n')
            elif module == 'script':
                script_url = f'{base}/api/studio/scripts/{project_id}'
                common += ('This project stores screenplay scenes, project-wide creative notes, production parts, named asset prompts and per-part video prompts. An ordinary canvas handles media production. Connecting, reading, and saving do not call a model. Read the running service OpenAPI; do not edit project files directly.\n'
                           f'Markdown exchange format is laohu-manuscript-v1: export with GET {script_url}/markdown; import through commands using action "import_markdown" and args {{body_markdown,replace}}, with replace as a JSON boolean. Use standard # {{episode title}} / ## {{scene title}} headings; names are arbitrary and body subheads start at ###. Only a standalone --- line splits segments; the one LF needed to put the delimiter on its own line is syntax, while additional blank lines stay in the body. Use replace:false for an empty project and explicitly use replace:true for existing content. Replacement archives the old tree/body references and creates fresh IDs; titles are never used to match IDs. Read the normalized imported Markdown from {script_url}/markdown/history/{{source_sha256}} using its source digest.\n'
                           f'Project summary: GET {script_url}. Read a scope with {script_url}/view?scope=root|episode|scene|segment&node_id=...; root needs no node_id. Scene detail and Unicode-codepoint segment ranges: GET {script_url}/scenes/{{scene_id}}. History list: GET {script_url}/history?cursor=&limit=; read a full historical draft at {script_url}/history/{{content_sha256}} using a digest listed for this project. Missing or corrupt body blobs fail closed rather than becoming blank text.\n'
                           f'Creative notes: GET {script_url}/view?scope=creative-notes returns blocks[0].body_markdown and the project revision. Use these project-wide notes for characters, relationships, background, timeline, and continuity rules. After confirmation, write action set_creative_notes with args {{body_markdown}}, expected_revision and request_id. Notes are separate from scene bodies, production parts, and canvas imports.\n'
                           f'Write with POST {script_url}/commands and {{request_id,expected_revision,action,args}}; recover a receipt with GET {script_url}/commands/{{request_id}}. Reuse a request_id only for the exact same payload. On 409 reread and merge. Actions and exact fields are listed in the OpenAPI discriminated union; unknown fields are rejected. restore_draft requires args {{source_sha256,replace_structured:true}} and a historical draft digest from this project; it restores that draft and archives the current structured episode/scene/segment graph and body references without changing canvas nodes. Segment start/end use Unicode code points, not UTF-16 offsets. create_scene creates one 0..0 empty segment even for an empty body; create_segment accepts {{scene_id,body_markdown,after_segment_id?,title?,client_ref?}} and permits empty text. update_scene takes {{scene_id,body_markdown}} and rebuilds ranges from standalone --- lines; only same-position segments with identical text retain IDs. Do not put a standalone --- inside one segment.\n'
                           'Handle screenplay imports and updates through the user’s Agent conversation. For a first import or additional parts, locate the destination ordinary canvas, check its existing nodes, and import the requested saved script scope. Create a canvas when the user asks for one.\n'
                           f'POST {base}/api/agent/canvases/{{canvas_id}}/commands with {{request_id,action:"import_script_segments",args:{{script_project_id:"{project_id}",source_revision,expected_canvas_revision,scope,mode}}}}. scope is {{"type":"project"}}, {{"type":"episode","ids":[...]}}, {{"type":"scene","ids":[...]}}, {{"type":"segments","ids":[...]}}, or {{"type":"parts","ids":[...]}}; if any selected segment is empty, the endpoint returns 409 EMPTY_SCRIPT_SEGMENT so the user can fill it first. Do not silently skip empty segments or create false progress. mode is append or new_snapshot. An append whose imported source changed returns 409; new_snapshot retains old nodes and adds a new source snapshot. One save creates screenplay/segment material nodes, story links, sourceRef provenance, and production-progress records. The durable receipt includes import_id, canvas revision, added/skipped counts, and node IDs. Reuse the same request_id and identical args to recover a lost response, including after restart; do not import again under a new ID. Use new_snapshot only for an explicitly requested separate snapshot.\n'
                           f'To edit the text in an imported node, read {base}/api/agent/canvases/{{canvas_id}}/nodes/{{node_id}}. Verify its ID, sourceRef, saved text, and the baseline from the start of the conversation. Submit update_node through the same canvas commands endpoint with args node_id, text, expected_canvas_revision, and expected_revision (the node’s creationRevision). This keeps the node ID, links, previous text versions, and original source snapshot. Read the original command result and verify the stored text. Report any divergence from the source snapshot. Edit only the named node. Change the screenplay project, other nodes, or run generation only on a separate explicit request.\n')
            elif module == 'novel':
                novel_url = f'{base}/api/studio/novels/{project_id}'
                common += ('This project manages volume/chapter text, a free-form Markdown setting library, and writing handoffs explicitly recorded by the user. Connecting, reading, saving, and context lookup do not call a model; explicit optimization of saved text uses the shared text flow below. Settings use seven categories—characters, relationships/factions, locations, props/resources, abilities/rules, worldbuilding, and events/timeline—but each entry is one Markdown document, not a fixed-field form. Story version/anchor and edit_revision are separate.\n'
                           f'Markdown exchange format is laohu-manuscript-v1: export with GET {novel_url}/markdown; import through commands using action "import_markdown" and args {{body_markdown,replace}}, with replace a JSON boolean. Use standard # {{volume title}} / ## {{chapter title}} headings; titles are arbitrary and body subheads start at ###. Nonempty content must explicitly include volumes and chapters; no unvolumed chapter is created. Empty volumes and chapters are preserved. Use replace:false for an empty project and explicitly use replace:true for existing content. Replacement archives the old tree/body references and creates fresh IDs; titles are never used to match IDs. Read the normalized imported Markdown from {novel_url}/markdown/history/{{source_sha256}} using its source digest.\n'
                           f'Directory: GET {novel_url}; body: GET {novel_url}/view?scope=root|volume|chapter&node_id=...; chapter detail: GET {novel_url}/chapters/{{chapter_id}}?edit_revision=.... Settings index: GET {novel_url}/settings?category_id=&cursor=&limit=; entry/version: GET {novel_url}/settings/{{entry_id}}?version_id=&edit_revision=; revision pages: GET {novel_url}/settings/{{entry_id}}/revisions?version_id=...&cursor=&limit=. Cursors are bound to project revision; after a write restart pagination. Archived entries can be restored; restoring an old edit revision creates a new revision and retains history.\n'
                           f'Chapter outline is separate from chapter body: read full outline_markdown with GET {novel_url}/chapters/{{chapter_id}}/outline. Omit outline_revision for current; pass ?outline_revision=N for an exact historical revision. The exact response fields are {{project_id,revision,parent_id,outline_revision,current_outline_revision,outline_sha256,outline_markdown,selected_revision}}; selected_revision is current or history. Legacy projects read as an empty outline at revision 0. Outlines are excluded from novel Markdown export, chapter body fingerprints, and body statistics.\n'
                           f'For a new chat, read {novel_url}/manifest first, then fetch {novel_url}/context?chapter_id=... as needed. The manifest is a compact directory with fingerprints, context pins, and the handoff entry point. Context expands only explicit pins/handoff and gives an unranked candidate index; latest version, version number, and chapter order do not decide applicability. Judge anchors against the actual scene. Changed basis fingerprints set needs_review without rewriting prose; a reordered chapter referenced by an anchor also needs review, without inferring applicability. Search: GET {novel_url}/search?q=...&scope=all|chapters|settings|handoff&cursor=&limit=&include_drafts=false. Draft setting versions are excluded by default; pass include_drafts=true to include them. Handoff: GET {novel_url}/handoff?record_id=&edit_revision=; no saved record is a normal {{exists:false,record:null}} response.\n'
                           f'Write with POST {novel_url}/commands and {{request_id,expected_revision,action,args,expected_sources?}}; query receipt at GET {novel_url}/commands/{{request_id}}. set_chapter_outline takes args {{chapter_id,body_markdown}} and can be sent alone or inside batch; outline saves use the same project expected_revision/request_id, revision conflicts, and idempotent receipts, while maintaining separate outline_revision/history. add_setting_version requires based_on_version_id and expected_sources with {{entry_id,version_id,content_sha256}}, verified against the real baseline. basis_refs is a tagged union of {{kind:"chapter",chapter_id,content_sha256}} or {{kind:"setting",entry_id,version_id,content_sha256}}. Anchors are baseline, unspecified, chapter_boundary (chapter_id/side), or event (real timeline entry/version/side, optionally chapter_id). Do not invent a timestamp for a confirmed setting. Exact action fields come from OpenAPI; batch items are flat action/args objects and reject unknown fields. Same request_id plus identical payload recovers idempotently; changed payload, stale project revision, or stale expected_sources returns 409.\n'
                           'Write chapter or setting content only when explicitly requested. Editing Markdown does not implicitly change a story stage, confirmation status, baseline, or dependency references; use the separate explicit action. Never treat stored HTML or scripts as executable.\n')
            else:
                music_url = f'{base}/api/studio/music/{project_id}'
                common += ('Music project metadata and listing use the shared StudioProjectStore; musical content is loaded separately by project ID. Read the running service OpenAPI first and follow its actual routes. Never guess endpoints, write files directly, or bypass the workbench to read keys or disk. Connecting, reading, and saving do not create content or run a model.\n'
                           f'Song content: GET {music_url}. The response includes revision, source_sha256, title, lyrics, controlled_lyrics, style_prompt, exclude_prompt, notes, cover_prompt, title_candidates, selected_title_candidate_id, score_refs, reference_audio_refs, audio_variants, cover_variants, selected_audio_variant_id, selected_cover_variant_id, and mv_summary. source_versions preserve immutable lyric/style/source snapshots; source_sha256 is computed by the server, so do not guess its algorithm.\n'
                           'Map Dream Skills outputs to lyrics for plain lyrics, controlled_lyrics for lyrics with embedded singing cues, style_prompt for a three-part Style Prompt within 1,000 Unicode code points, exclude_prompt for optional platform exclusions, and cover_prompt for the laohu-cover prompt.\n'
                           f'The MV workflow and version operations are included below. For standalone reference, open the [music video production guide]({base}/api/studio/modules/music/mv.md?lang=en).\n'
                           f'Save with PUT {music_url} and expected_revision. Send only fields to change. Title candidates use title_candidates and selected_title_candidate_id; scores and reference audio use shared asset_id or result_id references. Score formats are abc, musicxml, or midi, and the server checks the shared file name, MIME, and actual content. An external Agent may attach existing work through audio_refs/cover_refs, but only resolvable shared media/result references are accepted. The server creates run IDs, source snapshots, and history metadata; clients cannot forge them. On 409 reread and merge against the current revision.\n'
                           'audio_variants and cover_variants retain immutable result versions and their accepted title, lyrics, style, notes, source hash, and project revision. Adopt a version explicitly through selected_audio_variant_id or selected_cover_variant_id, respectively. Save timed_lyrics by audio variant ID. Each row is {start,end?,text} with times in seconds. Media points to shared result IDs; do not copy files or expose disk paths.\n'
                           f'Editing and versions: PUT {music_url} with expected_revision and only changed fields. Autosave uses archive:false; finish with archive:true, archive_fields:["lyrics"]. The seven archivable text fields are `title`, `lyrics`, `controlled_lyrics`, `style_prompt`, `exclude_prompt`, `notes`, `cover_prompt`. To archive score drafts, use `scores`. Agent final writes default to archive:true. field_versions contains deduplicated per-field versions; source_versions are legacy whole-song snapshots. POST {music_url}/versions/{{field}}/{{version_id}}/restore with expected_revision restores a version of any of those seven text fields. Identical content reuses a version. Adopt a saved score through selected_score_ref_id. Edit ABC/MusicXML through score_edit:{{reference_id,source}}; score_drafts survive invalid input. Archiving creates an immutable shared reference and updates selected_score_ref_id; score_draft_error preserves validation failures. Resolve score drafts before generation. Copy and submit original ABC, never the note table; YuE2 has a bounded native dialect with Vocal/Ins voices, timing headers, section comments and chord symbols. Generic ABC is not verified YuE2 compatibility. Page actions only edit/manage; generate via Agent after an explicit user request.\n'
                           f'Music settings graph: GET {base}/api/studio/music/settings-canvas; reset: POST {base}/api/studio/music/settings-canvas/reset; Agent command route: POST {base}/api/agent/canvases/{{canvas_id}}/commands with canvas_id fixed to music-settings. The graph is separate from song content. It reuses shared canvas nodes, enabled model options, preflight, task execution, and managed-result collection; it creates no second credentials, model catalog, or executor. Reset clears only the graph and preserves songs, versions, shared media, and existing tasks/results.\n'
                           f'Only after an explicit generation request, POST {music_url}/generations. A song uses {{purpose:"song",slot:"music",output_node_id,client_operation_id,request,base_revision?}}; a cover uses purpose:"cover" and slot:"image". request carries this task’s inputs and follows the current shared node/model contract. At acceptance the server captures a private snapshot of the song source and settings-graph revision.\n'
                           f'List generations with GET {music_url}/generations; after submit, query the returned run_id with GET {music_url}/generations/{{run_id}}. After timeout or reconnect, query the original run_id. For uncertain POST acceptance, replay the exact request under its original ID only when the endpoint guarantees idempotency; never create a new ID for uncertainty. queued/running, status-query errors, `cancelled`, and user cancellation do not start another task. The explicitly authorized generation automatically retries a confirmed terminal `failed` task with a fresh operation ID within the same remaining three-attempt budget, without per-attempt confirmation; preserve and reuse the original request, keep old task/results, and never reset the budget. Compare only source revision/hash, settings revision and request/config identity fields applicable and available under the module contract; do not require absent metadata or invent a private-snapshot API. Stop if the original request cannot be retained/identified or available evidence shows a revision/configuration conflict. Recovery ends when the requested generation and any required result association are complete. If attaching a managed audio/image result fails after success, query that same task to retry association without resubmitting the model.\n')
        if module == 'novel':
            settings_canvas_id = 'novel-settings'
            settings_path = '/api/studio/novels/settings-canvas'
            settings_agent_path = '/api/agent/canvases/novel-settings/commands'
            generation_path = f'/api/studio/novels/{project_id}/generations'
            scopes = 'chapter, chapter_outline'
            read_source = (f'For chapter, read GET {novel_url}/chapters/{{chapter_id}}; use content_sha256 and the chapter revision. '
                           f'For chapter_outline, read GET {novel_url}/chapters/{{chapter_id}}/outline; use outline_sha256 and outline_revision.')
            if lang.startswith('en'):
                common += (f'Shared text settings graph: GET {base}{settings_path}; reset: POST {base}{settings_path}/reset; Agent commands: POST {base}{settings_agent_path}. '
                           f'The fixed graph identity is {settings_canvas_id}; it shares the ordinary canvas node, preflight, task, and managed-result services, and accepts text output only. Ordinary Agent run_node executions on this graph remain canvas tasks and do not update this manuscript. Reset clears only the graph, not projects, results, or tasks.\n'
                           f'Only after an explicit request to optimize non-empty saved text, read the exact source and submit POST {base}{generation_path} with {{scope,source_id,expected_source_revision,expected_source_sha256,output_node_id,client_operation_id,request:{{prompt,system_prompt?,parameters?,prompt_target_node_id?,field_inputs?}},base_revision?}}. Supported scopes: {scopes}. {read_source} An empty outline may be read with revision 0 and an empty digest, but cannot be optimized until it has been saved with content. base_revision, when supplied, is the manuscript project revision; the settings graph revision is read and pinned separately by the server. Never send source text in the request: the server reads and fingerprints it.\n'
                           f'The generation response includes run_id, status, source revision/digests, settings_revision, result_ids and verified text media for preview; query the same task with GET {base}{generation_path}/{{run_id}} or GET {base}/api/studio/tasks/{{run_id}}. The task stores its original source and request privately and recovers after restart. Apply only after reviewing the result: POST {base}{generation_path}/{{run_id}}/apply with {{result_id,request_id}}. Apply checks the exact source object revision and content hash atomically; same-source edits, including edit-then-revert, return 409 and leave the candidate available. A successful generation never changes manuscript text until apply succeeds. Reuse the identical client_operation_id and request after an uncertain submit; changed payload under that ID returns 409. Cancel the original run through POST {base}/api/canvas-tasks/{{run_id}}/cancel.\n')
            else:
                common += (f'共享文本配置图：GET {base}{settings_path}；重置：POST {base}{settings_path}/reset；Agent 命令：POST {base}{settings_agent_path}。'
                           f'配置图固定身份为 {settings_canvas_id}；复用普通画布节点、预检、任务与受管结果服务，仅允许 text 输出。Agent 普通 run_node 仍是画布任务，不会修改当前作品。重置只清空配置图，不删除作品、结果或任务。\n'
                           f'只有用户明确要求优化非空的已保存文本后，才读取对应来源并调用 POST {base}{generation_path}，JSON 为 {{scope,source_id,expected_source_revision,expected_source_sha256,output_node_id,client_operation_id,request:{{prompt,system_prompt?,parameters?,prompt_target_node_id?,field_inputs?}},base_revision?}}。支持范围：{scopes}。{read_source} 空章纲可作为读取状态返回 revision 0 和空哈希，但必须先保存非空章纲才能优化。base_revision 若提供，表示作品项目 revision；配置图 revision 由服务端单独读取并固定。不要把正文文本放进请求，服务端会按真实对象读取并计算指纹。\n'
                           f'生成回执含 run_id、status、来源修订与指纹、settings_revision、result_ids 及可预览的已验证文本结果；用 GET {base}{generation_path}/{{run_id}} 或 GET {base}/api/studio/tasks/{{run_id}} 查询原任务。原请求和来源快照私下保存，服务重启后仍可恢复。审阅后明确采用：POST {base}{generation_path}/{{run_id}}/apply，JSON {{result_id,request_id}}。采用时服务端原子核对精确来源对象 revision 与正文哈希；来源被修改（包括修改后改回）返回 409，候选仍保留。生成成功本身不会改变作品正文，只有采用成功后才会写入。提交结果不确定时用相同 client_operation_id 和完整相同请求恢复；同 ID 改载荷返回 409。停止原任务：POST {base}/api/canvas-tasks/{{run_id}}/cancel。\n')

        if module == 'hypit':
            if lang.startswith('en'):
                common += (f'Video Cloning configuration: GET {base}/api/hypit/settings-canvas; fixed canvas ID hypit-settings. '
                           f'Read the graph, purpose outputs, source nodes, connections, input locks, and saved parameters; use POST {base}/api/agent/canvases/hypit-settings/commands for ordinary node operations. '
                           'Keep the saved model/application/workflow and its real Schema. One-off overrides must use exact supported field keys, preserve explicit empty values, and never overwrite saved defaults or locked input materials. '
                           'Output ports have no separate test/run entry; run the actual source execution node. A connected port is not proof of successful generation. '
                           'Legacy /api/studio/hypit/models/settings and project binding routes are compatibility projections, not a second configuration source. '
                           'Native projects keep <import as="studio" from="@laohu/studio-models@1"/> and studio:Image, studio:Video, studio:Speech, studio:Audio, studio:Music; text uses text:Value from @hypit/text@1. '
                           'Speech means voice-over, Audio means sound effects, and Music means music. Check the current native Schema for supported input elements and parameters, then check/plan before an explicitly requested build. '
                           'Paid provider calls remain possible; keep original operation IDs, task snapshots, and shared result references.\n')
            else:
                common += (f'视频克隆能力配置：GET {base}/api/hypit/settings-canvas；固定画布 ID 为 hypit-settings。'
                           f'读取用途输出、来源节点、连线、输入锁与已保存参数；普通节点操作使用 POST {base}/api/agent/canvases/hypit-settings/commands。'
                           '沿用已保存模型、AI 应用或工作流的真实 Schema；单次覆盖只用精确支持的字段键，保留显式空值，不覆盖已保存默认配置或锁定素材。'
                           '输出端口不提供独立测试或运行入口，运行真实来源执行节点；已连接不代表生成成功。'
                           '旧 /api/studio/hypit/models/settings 与项目 binding 仅是兼容投影，不是第二份配置真源。'
                           '原生工程保留 <import as="studio" from="@laohu/studio-models@1"/> 和 studio:Image、studio:Video、studio:Speech、studio:Audio、studio:Music；文本使用 @hypit/text@1 的 text:Value。'
                           'Speech 对应配音，Audio 对应音效，Music 对应音乐；实际输入元素与参数以当前原生 Schema 为准。先 check、plan，用户要求生成后才 build。'
                           '真实模型调用可能收费；保留原操作 ID、任务快照和共享结果引用。\n')
        media_api = f'{base}/api/studio/project-media'
        references_api = f'{media_api}/{module}/{project_id}/references/{{media_id}}'
        node_api = f'{media_api}/{module}/{project_id}/canvas-references'
        selection = '{"canvas_id":"<canvas_id>","selections":[{"node_number":12},{"node_number":17,"version_number":2,"item_number":1}]}'
        if language == 'en':
            common += (f'\n## Use a canvas node by number\n\n'
                       '“Add node 12 and the first item of result 2 from node 17 to this project’s media.” '
                       f'Use the connected canvas or resolve the named project through GET {base}/api/studio/projects?module=canvas. '
                       'Verify both projects with agent-context. If the destination is a different project, use its routes. '
                       'Ask only about ambiguous choices. Resolve IDs for the user.\n\n'
                       f'1. Read only with POST {node_api}/resolve and `{selection}`. Replace <canvas_id> with the verified ID. '
                       'Numbers start at 1. Omit version_number for the saved current output. When there are multiple items, '
                       'use item_number or all_items=true for an explicit request for all.\n'
                       f'2. To add references, PUT {node_api} with the returned commit object as the entire JSON body. '
                       'Check routes.project_media for each items[].media_id in ids with the linked role for this project. '
                       'On 409, compare updated choices before writing. Report source numbers, destination and outcome.\n'
                       '3. To use a specific item, compare the saved revisions with the preview and follow the destination editing guide. '
                       'For animation input, POST items[].reference to the destination /inputs. For a new avatar portrait use items[].media_id as source_id. '
                       'For a song cover, append the reference via cover_refs and select the returned matching cover_variants[].id via selected_cover_variant_id. '
                       'Guard each edit with its current revision where supported and read back the result. Resolve alone does not link, edit or generate.\n\n')
            common += (f'Project media: GET {media_api}?module={module}&project_id={project_id}. To find reusable files across projects, GET {media_api}. '
                       f'Each item groups identical bytes by sha256 and lists its stable material/result IDs, sources and project uses. When asked to keep a reference, PUT {references_api}; DELETE the same URL to remove that explicit reference. '
                       'Use an existing ID from ids. Attaching only adds an item to the project media list. Use the module’s own editing contract to place it in the work. Settings tests without a target project stay unassigned.\n')
        else:
            common += (f'\n## 口述画布编号调用素材\n\n'
                       '“把画布 12 号和 17 号结果 2 的第一张放进这个项目的素材。”'
                       f'沿用已接入的来源画布，按名称寻找作品用 GET {base}/api/studio/projects?module=canvas。'
                       '用 agent-context 核对来源和目标。目标是其他作品时用目标的 routes。编号和名称由 Agent 换成内部 ID，同名或歧义时只询问缺少的信息。\n\n'
                       f'1. 只读预检用 POST {node_api}/resolve，发送 `{selection}`，把 <canvas_id> 换成来源 ID。'
                       '编号从 1 开始，省略 version_number 取当前已保存的素材。多项用 item_number 指定第几项，明确说全部才用 all_items=true。\n'
                       f'2. 要求加入项目素材时，将返回的 commit 对象直接作为 JSON 请求体 PUT {node_api}。'
                       '按 routes.project_media 回读，核对每个 items[].media_id 在 ids 内，且目标的 roles 包含 linked。'
                       '遇 409 重读核对差异，选择有变化时先澄清。回执说清来源编号、目标作品与实际结果。\n'
                       '3. 要求实际使用时，先对照预检与作品的修订号，按目标模块编辑契约和修订保护操作并回读。'
                       '“把 12 号导入这部动画”将对应项的 reference 对象 POST 到动画 /inputs。“把 12 号作为新角色立绘”把 media_id 填入角色 source_id。'
                       '“用 12 号做这首歌的封面”先用 cover_refs 数组加入该 reference，再从 cover_variants 找到对应 ID，以新修订号保存 selected_cover_variant_id。'
                       '只查编号不关联，关联不代表已采用，均不触发生成。\n\n')
            common += (f'本项目素材：GET {media_api}?module={module}&project_id={project_id}。跨项目查找可复用文件：GET {media_api}。'
                       '同一内容按 sha256 汇总，ids 保留原有素材和结果标识，projects 列出可核实的来源和使用项目。'
                       f'用户要求把已有素材加入本项目时，从 ids 取一个标识调用 PUT {references_api}；移除手动关联用同地址 DELETE。'
                       '加入项目素材只保存引用。插入画布、作为文章封面、剪入动画等操作沿用各模块原有契约。未指定作品的设置页试跑保留在总库。\n')
        if module == 'motion':
            common += (f'Use the workspace directory returned for this project. Native uploads and completed renders are indexed in the shared library. POST {base}/api/studio/motion/projects/{project_id}/media/sync to reconcile and inspect errors. Keep the original shared ID when reusing media; import into the native bin with /inputs.\n' if language == 'en' else
                       f'动画工程使用 workspace 返回的项目目录。原生上传素材和正式导出自动进入同一个素材库。需要立即核对时，POST {base}/api/studio/motion/projects/{project_id}/media/sync，检查 items 和 errors。'
                       '简报、时间线、缓存和自动预览保留在工程中。\n')
            common += (f'GET {base}/api/studio/motion/library/state to read the selected reference basket items and their notes when using references for this project.\n'
                       if language == 'en' else
                       f'本轮需要使用创作参考时，GET {base}/api/studio/motion/library/state 读取参考篮中已选条目及备注。\n')
        common += capability_usage_guide(module, project_id, base, lang)
        if module == 'music':
            common += '\n\n' + music_mv_guide(base, language, project_id)
        return PlainTextResponse('# '+('Project integration guide' if lang.startswith('en') else '项目对接文档')+'\n\n'+common, media_type='text/markdown; charset=utf-8')

    @router.get('/projects/{project_id}/connection')
    async def connection(project_id: str, request: Request, module: str = 'canvas', lang: str = 'zh'):
        project = await lookup_project(project_id, module)
        base = str(request.base_url).rstrip('/')
        language = 'en' if lang.startswith('en') else 'zh'
        document = f'{base}/api/studio/projects/{project_id}/connection.md?module={module}&lang={language}'
        name = json.dumps(project.get('name') or project.get('title') or project_id, ensure_ascii=False)
        identity = studio_module_identity(module)
        if language == 'en':
            text = (f'Connect to {identity.label_en} ({module}), project {project_id}, name {name}.\n'
                    f'Read the project guide: {document}\n'
                    'Verify with the initial GETs. Report the name, ID and one fact. '
                    'Continue with any requested task after verification. For connection alone, report the readback. Identify any failed step.')
        else:
            text = (f'请接入老胡画梦枋的{identity.label_zh}项目。模块 {module}，项目 ID {project_id}，名称 {name}。\n'
                    f'先读这个项目的接入文档：{document}\n'
                    '按“首次接入这个项目”实际读取，回复核实后的项目名、ID 和一项读到的内容。核验通过后，直接继续执行我已交代的具体任务，一并回复执行结果。若我只要求接入，只回复核验结果。无法核实时说明失败在哪一步。')
        if read_snapshot is not None:
            context = f'{base}/api/studio/projects/{project_id}/agent-context?module={module}&lang={language}'
            if language == 'en':
                text = (f'Connect to {identity.label_en}, project {project_id}, {name}. GET {context} once. '
                        'Verify project.id and module, report the returned name and one fact. Continue with my requested '
                        'task after verification. For connection alone, stop there. Operation guide when needed: '+document)
            else:
                text = (f'接入{identity.label_zh}项目 {name}（{project_id}）。先 GET {context}，'
                        '核对 project.id 和 project.module，回复项目现名、ID 和 fact 中的一项实际内容。'
                        '我已交代具体任务时，核验后直接执行；只要求接入就到此为止。按需查操作说明：'+document)
        if module == 'motion':
            text += '\n' + MOTION_PROGRESS_INSTRUCTION[language]
        if module == 'live2d':
            text += ('\nFor production, read the guide first. Use the supplied drawing or generate the requested portrait, then rig and verify it in this project.'
                     if language == 'en' else '\n收到制作要求先读上面的操作说明。用我给的图，或按我的要求生成正面立绘，再按部件拆解、绑定并在本项目验收。')
        result = {'project_id':project_id, 'module':module, 'project':project, 'text':text, 'document_url':document}
        if read_snapshot is not None:
            result['context_url'] = context
        return result

    @router.get('/modules/{module}/preparation')
    async def preparation(module: str, request: Request, lang: str = 'zh'):
        if module not in PREPARATION_MODULE_IDS:
            raise HTTPException(404, '模块不存在')
        language='en' if lang.startswith('en') else 'zh'
        document=f"{str(request.base_url).rstrip('/')}/api/studio/modules/{module}/preparation.md?lang={language}"
        text=f'我准备使用老胡画梦枋（laohu-creative-studio）的 {studio_module_identity(module).label_zh} 模块。请读取技能准备文档：{document}\n检查官方仓库版本；发现新版先告知并询问，仅获准后才更新并保留本地改动。缺仓库才安装，完成准备后等待我选择项目与创作要求，不自动创作。'
        if language=='en':
            text=f'I plan to use the {studio_module_identity(module).label_en} module in Laohu Creative Studio (laohu-creative-studio). Read the preparation guide: {document}\nCheck the official version; report newer releases and ask before updating. Update only with approval and preserve local changes; install only if missing, then wait for me to choose a project and provide the creative request.'
        if module == 'article':
            text=f'我准备使用老胡画梦枋的文章创作模块。请读取技能准备文档：{document}\n先检查官方仓库版本；发现新版先告知并询问，未经同意不更新。缺仓库才安装；后续明确要求排版时再选 `/laohu-htmlshow`，不单独注册三级能力。完成准备后等待我选择文章项目与创作要求。'
            if language == 'en':
                text=f'I plan to use Laohu Creative Studio’s Article Writing module. Read the preparation guide: {document}\nCheck the official version and ask before updating; install only if missing. Choose `/laohu-htmlshow` only for a later layout request; do not register its level-three Skill separately. Then wait for me to choose an article project and provide the creative request.'
        elif module == 'music':
            text=f'我准备使用老胡画梦枋的音乐模块。请读取技能准备文档：{document}\n只在后续明确要求创作时再查找适用能力；不把 Skill 打包进工作台。完成准备后等待我选择歌曲项目与创作要求，不自动生成。'
            if language == 'en':
                text=f'I plan to use Laohu Creative Studio’s music module. Read the preparation guide: {document}\nDiscover a suitable capability only for a later explicit creative request; do not bundle Skills in the workbench. Then wait for me to choose a song project and provide the request. Do not generate automatically.'
        elif module == 'script':
            text=f'我准备使用老胡画梦枋的短剧创作模块。请读取技能准备文档：{document}\n短剧创作保存集场正文、创作说明、视频分段、资产和视频提示词；连接、读取和保存不自动调用模型。完成准备后等待我选择剧本项目与创作要求，不自动创作。'
            if language == 'en':
                text=f'I plan to use Laohu Creative Studio’s Short Drama Writing module. Read the preparation guide: {document}\nIt manages screenplay scenes, project-wide creative notes, production parts, named asset prompts and per-part video prompts. Connecting, reading, and saving do not call a model. Then wait for me to choose a script project and provide the request; do not create content automatically.'
        elif module == 'novel':
            text=f'我准备使用老胡画梦枋的小说模块。请读取技能准备文档：{document}\n小说模块管理卷章正文、Markdown设定库和明确保存的创作接续；连接、读取和保存不自动调用模型。只有后续明确要求优化已保存文本时，才使用共享文本流程。完成准备后等待我选择小说项目与创作要求，不自动创作。'
            if language == 'en':
                text=f'I plan to use Laohu Creative Studio’s novel module. Read the preparation guide: {document}\nIt manages volume/chapter text, a Markdown setting library, and explicitly saved writing handoffs. Connecting, reading, and saving do not call a model; only an explicit request to optimize saved text uses the shared text flow. Then wait for me to choose a novel project and provide the request; do not create content automatically.'
        return {'module':module, 'optional':True, 'text':text, 'document_url':document}

    return router
