import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_node(expression):
    result = subprocess.run(
        ["node", "-e", expression],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise AssertionError(f"node failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
    return json.loads(result.stdout)


class CanvasSyncTests(unittest.TestCase):
    def test_pending_conflicts_survive_same_revision_poll_and_preserve_new_nonconflicting_edits(self):
        data = run_node(
            r'''
const {mergeKeepingConflicts, resolveConflicts} = require('./static/js/canvas-sync.js');
const base = {id:'c',revision:1,updated_at:10,viewport:{x:0,y:0,scale:1},settings:{theme:'base'},nodes:[
  {id:'n1',displayNumber:1,promptDraftText:'original',title:'one'},
  {id:'n2',displayNumber:2,promptDraftText:'other',title:'two'}
],connections:[]};
const local = JSON.parse(JSON.stringify(base));
local.nodes[0].promptDraftText='local';
local.viewport={x:40,y:50,scale:1.2};
const remote = JSON.parse(JSON.stringify(base));
remote.revision=2;remote.updated_at=20;remote.nodes[0].promptDraftText='server';
const first=mergeKeepingConflicts(base,local,remote,[]);
const nextLocal=JSON.parse(JSON.stringify(first.canvas));
nextLocal.nodes[1].promptDraftText='local-other';
const nextRemote=JSON.parse(JSON.stringify(remote));
nextRemote.revision=3;nextRemote.updated_at=30;nextRemote.nodes[1].title='server-title';nextRemote.settings.theme='server-theme';
const repeated=mergeKeepingConflicts(remote,nextLocal,nextRemote,first.conflicts);
const resolvedLocal=resolveConflicts(repeated.canvas,repeated.conflicts,'local');
const resolvedRemote=resolveConflicts(repeated.canvas,repeated.conflicts,'remote');
console.log(JSON.stringify({
  first:first.conflicts.map(item=>item.path),
  repeated:repeated.conflicts.map(item=>item.path),
  local:resolvedLocal,remote:resolvedRemote,
  pendingPrompt:repeated.canvas.nodes.find(n=>n.id==='n1').promptDraftText
}));
'''
        )
        self.assertEqual(data["first"], ["nodes.n1.promptDraftText"])
        self.assertEqual(data["repeated"], ["nodes.n1.promptDraftText"])
        self.assertEqual(data["pendingPrompt"], "local")
        for key, prompt in (("local", "local"), ("remote", "server")):
            canvas = data[key]
            nodes = {item["id"]: item for item in canvas["nodes"]}
            self.assertEqual(nodes["n1"]["promptDraftText"], prompt)
            self.assertEqual(nodes["n2"]["promptDraftText"], "local-other")
            self.assertEqual(nodes["n2"]["title"], "server-title")
            self.assertEqual(canvas["settings"]["theme"], "server-theme")
            self.assertEqual(canvas["revision"], 3)
            self.assertEqual(canvas["updated_at"], 30)
            self.assertEqual(canvas["viewport"], {"x": 40, "y": 50, "scale": 1.2})

    def test_pending_delete_edit_conflict_promotes_to_entity_and_uses_entity_ids_with_dots(self):
        data = run_node(
            r'''
const {mergeKeepingConflicts, resolveConflicts} = require('./static/js/canvas-sync.js');
const nodeId='node.with.dots', versionId='version.with.dots';
const base={id:'c',revision:1,updated_at:10,viewport:{x:0,y:0,scale:1},settings:{},nodes:[
  {id:nodeId,displayNumber:1,title:'base',resultVersions:[{id:versionId,title:'base-result'}]},
  {id:'n2',displayNumber:2,title:'keep',inputNodeIds:[nodeId]},
  {id:'group.with.dots',displayNumber:3,type:'smart-group',title:'group',items:[nodeId,'n2']}
],connections:[{id:'edge.with.dots',from:nodeId,to:'n2'}]};
const local=JSON.parse(JSON.stringify(base));
local.nodes[0].resultVersions[0].title='local-result';
const remote=JSON.parse(JSON.stringify(base));
remote.revision=2;remote.updated_at=20;remote.nodes[0].resultVersions[0].title='remote-result';
const first=mergeKeepingConflicts(base,local,remote,[]);
const nextLocal=JSON.parse(JSON.stringify(first.canvas));
nextLocal.nodes=nextLocal.nodes.filter(node=>node.id!==nodeId);
nextLocal.connections=[];
const nextRemote=JSON.parse(JSON.stringify(remote));
nextRemote.revision=3;nextRemote.updated_at=30;nextRemote.nodes[0].title='server-edit';
const pending=mergeKeepingConflicts(remote,nextLocal,nextRemote,first.conflicts);
const selectedRemote=resolveConflicts(pending.canvas,pending.conflicts,'remote',{local:nextLocal,remote:nextRemote});
const selectedLocal=resolveConflicts(pending.canvas,pending.conflicts,'local',{local:nextLocal,remote:nextRemote});
console.log(JSON.stringify({
  firstPath:first.conflicts[0].path,firstParts:first.conflicts[0].pathParts,
  pendingPaths:pending.conflicts.map(item=>item.path),pendingParts:pending.conflicts[0]?.pathParts,
  remoteNodes:selectedRemote.nodes,remoteConnections:selectedRemote.connections,
  localNodes:selectedLocal.nodes,localConnections:selectedLocal.connections,
  remoteRefs:selectedRemote.nodes.filter(node=>node.id==='n2'||node.id==='group.with.dots'),
  localRefs:selectedLocal.nodes.filter(node=>node.id==='n2'||node.id==='group.with.dots')
}));
'''
        )
        self.assertEqual(data["firstPath"], "nodes.node.with.dots.resultVersions.version.with.dots.title")
        self.assertEqual(data["pendingPaths"], ["nodes.node.with.dots"])
        self.assertEqual(
            data["pendingParts"],
            [
                {"kind": "property", "key": "nodes"},
                {"kind": "entity", "entityKind": "node", "id": "node.with.dots"},
            ],
        )
        self.assertEqual({node["id"] for node in data["remoteNodes"]}, {"node.with.dots", "n2", "group.with.dots"})
        remote_nodes = {node["id"]: node for node in data["remoteNodes"]}
        self.assertEqual(remote_nodes["node.with.dots"]["title"], "server-edit")
        self.assertEqual(data["remoteConnections"], [{"id": "edge.with.dots", "from": "node.with.dots", "to": "n2"}])
        remote_refs = {node["id"]: node for node in data["remoteRefs"]}
        self.assertEqual(remote_refs["n2"]["inputNodeIds"], ["node.with.dots"])
        self.assertEqual(remote_refs["group.with.dots"]["items"], ["node.with.dots", "n2"])
        self.assertEqual({node["id"] for node in data["localNodes"]}, {"n2", "group.with.dots"})
        self.assertEqual(data["localConnections"], [])
        local_refs = {node["id"]: node for node in data["localRefs"]}
        self.assertEqual(local_refs["n2"]["inputNodeIds"], [])
        self.assertEqual(local_refs["group.with.dots"]["items"], ["n2"])

    def test_pending_nested_object_delete_promotes_conflict_to_restorable_parent(self):
        data = run_node(
            r'''
const {mergeKeepingConflicts, resolveConflicts} = require('./static/js/canvas-sync.js');
const base={id:'c',revision:1,updated_at:10,viewport:{x:0,y:0,scale:1},nodes:[],connections:[],settings:{bundle:{x:'base',y:'keep'}}};
const local=JSON.parse(JSON.stringify(base));local.settings.bundle.x='local';
const remote=JSON.parse(JSON.stringify(base));remote.revision=2;remote.updated_at=20;remote.settings.bundle.x='server';
const first=mergeKeepingConflicts(base,local,remote,[]);
const nextLocal=JSON.parse(JSON.stringify(first.canvas));delete nextLocal.settings.bundle;
const nextRemote=JSON.parse(JSON.stringify(remote));nextRemote.revision=3;nextRemote.updated_at=30;nextRemote.settings.bundle.y='server-later';
const pending=mergeKeepingConflicts(remote,nextLocal,nextRemote,first.conflicts);
const localResult=resolveConflicts(pending.canvas,pending.conflicts,'local');
const remoteResult=resolveConflicts(pending.canvas,pending.conflicts,'remote');
console.log(JSON.stringify({path:pending.conflicts.map(item=>item.path),local:localResult.settings,remote:remoteResult.settings}));
'''
        )
        self.assertEqual(data["path"], ["settings.bundle"])
        self.assertEqual(data["local"], {})
        self.assertEqual(data["remote"]["bundle"], {"x": "server", "y": "server-later"})

    def test_conflict_resolution_changes_only_conflicted_values_and_keeps_remote_revision(self):
        data = run_node(
            r'''
const {merge, resolveConflicts} = require('./static/js/canvas-sync.js');
const base = {
  id: 'canvas-1', revision: 4, updated_at: 40, nextNodeNumber: 3,
  viewport: {x: 0, y: 0, scale: 1}, settings: {quality: 'standard', count: 1},
  nodes: [
    {id:'n1', displayNumber:1, title:'原名', promptDraftText:'原提示', x:0, y:0,
     resultVersions:[{id:'v1', images:[{url:'/api/results/v1'}]}]},
    {id:'n2', displayNumber:2, title:'第二节点', x:10, y:10}
  ], connections: []
};
const local = JSON.parse(JSON.stringify(base));
local.viewport = {x: 220, y: 100, scale: 1.4};
local.nodes[0].title = '本页标题';
local.nodes[0].promptDraftText = '本页提示';
local.nodes[1].x = 25;
local.nodes[0].resultVersions.push({id:'v-local', images:[{url:'/api/results/local'}]});
local.nodes.push({id:'local-new', displayNumber:3, title:'本页新节点'});
local.settings.quality = 'high';
const remote = JSON.parse(JSON.stringify(base));
remote.revision = 5;
remote.updated_at = 55;
remote.viewport = {x:-500, y:-100, scale:.5};
remote.nodes[0].title = '已保存标题';
remote.nodes[0].x = 90;
remote.nodes[0].resultVersions.push({id:'v-remote', images:[{url:'/api/results/remote'}]});
remote.nodes[1].title = '已保存第二节点';
remote.nodes.push({id:'remote-new', displayNumber:3, title:'已保存新节点'});
remote.settings.count = 3;
const before = JSON.stringify({base, local, remote});
const merged = merge(base, local, remote);
const localResult = resolveConflicts(merged.canvas, merged.conflicts, 'local');
const remoteResult = resolveConflicts(merged.canvas, merged.conflicts, 'remote', {local, remote});
console.log(JSON.stringify({
  paths: merged.conflicts.map(item => item.path),
  local: localResult,
  remote: remoteResult,
  inputsUnchanged: before === JSON.stringify({base, local, remote})
}));
'''
        )
        self.assertEqual(data["paths"], ["nodes.n1.title"])
        self.assertTrue(data["inputsUnchanged"])
        for key, expected_title in (("local", "本页标题"), ("remote", "已保存标题")):
            canvas = data[key]
            nodes = {item["id"]: item for item in canvas["nodes"]}
            self.assertEqual(nodes["n1"]["title"], expected_title)
            self.assertEqual(nodes["n1"]["promptDraftText"], "本页提示")
            self.assertEqual(nodes["n1"]["x"], 90)
            self.assertEqual(
                {item["id"] for item in nodes["n1"]["resultVersions"]},
                {"v1", "v-local", "v-remote"},
            )
            self.assertEqual(nodes["n2"]["title"], "已保存第二节点")
            self.assertEqual(nodes["n2"]["x"], 25)
            self.assertIn("local-new", nodes)
            self.assertIn("remote-new", nodes)
            self.assertEqual(canvas["settings"], {"quality": "high", "count": 3})
            self.assertEqual(canvas["revision"], 5)
            self.assertEqual(canvas["updated_at"], 55)
            self.assertEqual(canvas["viewport"], {"x": 220, "y": 100, "scale": 1.4})

    def test_conflict_resolution_can_choose_node_deletion_or_remote_edit(self):
        data = run_node(
            r'''
const {merge, resolveConflicts} = require('./static/js/canvas-sync.js');
const base = {id:'c', revision:2, updated_at:20, viewport:{x:1,y:2,scale:1}, nodes:[{id:'n1',title:'base'},{id:'n2',title:'keep'}], connections:[], settings:{}};
const local = {...base, nodes:[{id:'n2',title:'keep'}]};
const remote = {...base, revision:3, updated_at:30, nodes:[{id:'n1',title:'remote edit'},{id:'n2',title:'keep'}]};
const merged = merge(base, local, remote);
const localResult = resolveConflicts(merged.canvas, merged.conflicts, 'local');
const remoteResult = resolveConflicts(merged.canvas, merged.conflicts, 'remote');
console.log(JSON.stringify({
  paths:merged.conflicts.map(item=>item.path),
  local:localResult.nodes,
  remote:remoteResult.nodes,
  revision:remoteResult.revision,
  updated_at:remoteResult.updated_at,
  viewport:remoteResult.viewport
}));
'''
        )
        self.assertEqual(data["paths"], ["nodes.n1"])
        self.assertEqual([item["id"] for item in data["local"]], ["n2"])
        remote_nodes = {item["id"]: item for item in data["remote"]}
        self.assertEqual(remote_nodes["n1"]["title"], "remote edit")
        self.assertEqual(remote_nodes["n2"]["title"], "keep")
        self.assertEqual(data["revision"], 3)
        self.assertEqual(data["updated_at"], 30)
        self.assertEqual(data["viewport"], {"x": 1, "y": 2, "scale": 1})

    def test_node_restore_preserves_reference_and_connection_order(self):
        data = run_node(
            r'''
const {merge, resolveConflicts} = require('./static/js/canvas-sync.js');
const base = {
  revision: 4, updated_at: 40, viewport:{x:0,y:0,scale:1}, settings:{},
  nodes:[
    {id:'t1',title:'first'}, {id:'t2',title:'middle'},
    {id:'a',title:'A'}, {id:'b',title:'B'}, {id:'c',title:'C'}, {id:'d',title:'D'},
    {id:'input',type:'image',inputNodeIds:['t1','a','t2','c']},
    {id:'group',type:'smart-group',items:['a','t1','b','t2','c']},
    {id:'app',type:'api-app',items:['t1','app-value','t2']}
  ],
  connections:[
    {id:'edge-before',from:'a',to:'b'}, {id:'edge-t1',from:'t1',to:'a'},
    {id:'edge-middle',from:'b',to:'c'}, {id:'edge-t2',from:'t2',to:'c'},
    {id:'edge-after',from:'c',to:'d'}
  ]
};
const local=JSON.parse(JSON.stringify(base));
local.nodes=local.nodes.filter(node=>node.id!=='t1'&&node.id!=='t2');
local.nodes.find(node=>node.id==='input').inputNodeIds=['a','new-member','c'];
local.nodes.find(node=>node.id==='group').items=['a','new-member','b','c'];
local.nodes.push({id:'new-member',title:'new member'});
local.connections=[
  {id:'edge-before',from:'a',to:'b'}, {id:'edge-new',from:'b',to:'d'},
  {id:'edge-middle',from:'b',to:'c'}, {id:'edge-after',from:'c',to:'d'}
];
const remote=JSON.parse(JSON.stringify(base));
remote.revision=5;remote.updated_at=50;
remote.nodes.find(node=>node.id==='t1').title='remote first';
remote.nodes.find(node=>node.id==='t2').title='remote middle';
const merged=merge(base,local,remote);
const restored=resolveConflicts(merged.canvas,merged.conflicts,'remote',{local,remote});
const deleted=resolveConflicts(merged.canvas,merged.conflicts,'local',{local,remote});
const byId=canvas=>Object.fromEntries(canvas.nodes.map(node=>[node.id,node]));
console.log(JSON.stringify({
  paths:merged.conflicts.map(item=>item.path),
  restored:{
    inputNodeIds:byId(restored).input.inputNodeIds,
    groupItems:byId(restored).group.items,
    appItems:byId(restored).app.items,
    nodeIds:restored.nodes.map(node=>node.id),
    connectionIds:restored.connections.map(edge=>edge.id)
  },
  deleted:{groupItems:byId(deleted).group.items,appItems:byId(deleted).app.items}
}));
'''
        )
        self.assertEqual(data["paths"], ["nodes.t1", "nodes.t2"])
        self.assertEqual(data["restored"]["inputNodeIds"], ["t1", "a", "t2", "new-member", "c"])
        self.assertEqual(data["restored"]["groupItems"], ["a", "t1", "new-member", "b", "t2", "c"])
        self.assertEqual(data["restored"]["appItems"], ["t1", "app-value", "t2"])
        self.assertIn("new-member", data["restored"]["nodeIds"])
        self.assertEqual(
            data["restored"]["connectionIds"],
            ["edge-before", "edge-t1", "edge-new", "edge-middle", "edge-t2", "edge-after"],
        )
        self.assertEqual(data["deleted"]["groupItems"], ["a", "new-member", "b", "c"])
        self.assertEqual(data["deleted"]["appItems"], ["t1", "app-value", "t2"])

    def test_three_way_merge_combines_different_node_fields_and_settings(self):
        data = run_node(
            r'''
const {merge} = require('./static/js/canvas-sync.js');
const base = {
  revision: 4,
  viewport: {x: 0, y: 0, scale: 1},
  settings: {quality: 'standard', count: 1},
  nodes: [{id: 'n1', title: '原名', x: 0, y: 0, promptDraftText: '原提示', displayNumber: 1}],
  connections: []
};
const local = JSON.parse(JSON.stringify(base));
local.nodes[0].x = 240;
local.settings.quality = 'high';
local.viewport = {x: 90, y: 12, scale: 1.4};
const remote = JSON.parse(JSON.stringify(base));
remote.nodes[0].title = '远端名';
remote.settings.count = 3;
remote.viewport = {x: -500, y: -300, scale: 0.4};
const result = merge(base, local, remote);
console.log(JSON.stringify({
  node: result.canvas.nodes[0],
  settings: result.canvas.settings,
  viewport: result.canvas.viewport,
  conflicts: result.conflicts
}));
'''
        )
        self.assertEqual(data["node"]["x"], 240)
        self.assertEqual(data["node"]["title"], "远端名")
        self.assertEqual(data["settings"], {"quality": "high", "count": 3})
        self.assertEqual(data["viewport"], {"x": 90, "y": 12, "scale": 1.4})
        self.assertEqual(data["conflicts"], [])

    def test_same_field_conflict_keeps_local_draft_and_reports_path(self):
        data = run_node(
            r'''
const {merge} = require('./static/js/canvas-sync.js');
const base = {nodes: [{id: 'n1', title: '原名', promptDraftText: '原提示'}], connections: [], settings: {}};
const local = {nodes: [{id: 'n1', title: '本地名', promptDraftText: '本地提示'}], connections: [], settings: {}};
const remote = {nodes: [{id: 'n1', title: '远端名', promptDraftText: '远端提示'}], connections: [], settings: {}};
const result = merge(base, local, remote);
console.log(JSON.stringify({node: result.canvas.nodes[0], conflicts: result.conflicts}));
'''
        )
        self.assertEqual(data["node"]["title"], "本地名")
        self.assertEqual(data["node"]["promptDraftText"], "本地提示")
        self.assertEqual(
            {item["path"] for item in data["conflicts"]},
            {"nodes.n1.title", "nodes.n1.promptDraftText"},
        )

    def test_delete_vs_edit_is_a_conflict_and_preserves_local_deletion(self):
        data = run_node(
            r'''
const {merge} = require('./static/js/canvas-sync.js');
const base = {nodes: [{id: 'n1', title: '原名'}], connections: [], settings: {}};
const local = {nodes: [], connections: [], settings: {}};
const remote = {nodes: [{id: 'n1', title: '远端改名'}], connections: [], settings: {}};
const result = merge(base, local, remote);
console.log(JSON.stringify(result));
'''
        )
        self.assertEqual(data["canvas"]["nodes"], [])
        self.assertEqual(data["conflicts"][0]["path"], "nodes.n1")
        self.assertEqual(data["conflicts"][0]["kind"], "delete-vs-edit")

    def test_remote_task_result_is_added_without_overwriting_local_prompt(self):
        data = run_node(
            r'''
const {merge} = require('./static/js/canvas-sync.js');
const base = {
  nodes: [{id: 'n1', promptDraftText: '原提示', runStatus: 'queued', images: [], creationTasks: []}],
  connections: [], settings: {}
};
const local = JSON.parse(JSON.stringify(base));
local.nodes[0].promptDraftText = '本地正在编辑的提示';
const remote = JSON.parse(JSON.stringify(base));
remote.nodes[0].runStatus = 'succeeded';
remote.nodes[0].images = [{url: '/api/results/r1', kind: 'image'}];
remote.nodes[0].creationTasks = [{id: 'task-1', runStatus: 'succeeded', images: [{url: '/api/results/r1'}]}];
const result = merge(base, local, remote);
console.log(JSON.stringify(result));
'''
        )
        node = data["canvas"]["nodes"][0]
        self.assertEqual(node["promptDraftText"], "本地正在编辑的提示")
        self.assertEqual(node["runStatus"], "succeeded")
        self.assertEqual(node["images"][0]["url"], "/api/results/r1")
        self.assertEqual(node["creationTasks"][0]["id"], "task-1")

    def test_remote_connection_and_parallel_new_nodes_survive_with_unique_numbers(self):
        data = run_node(
            r'''
const {merge} = require('./static/js/canvas-sync.js');
const base = {
  nextNodeNumber: 3,
  nodes: [{id: 'n1', displayNumber: 1}, {id: 'n2', displayNumber: 2}],
  connections: []
};
const local = {
  nextNodeNumber: 3,
  nodes: [...base.nodes, {id: 'local-new', displayNumber: 3, title: '本地新建'}],
  connections: []
};
const remote = {
  nextNodeNumber: 3,
  nodes: [...base.nodes, {id: 'remote-new', displayNumber: 3, title: '远端新建'}],
  connections: [{id: 'edge-1', from: 'n1', to: 'remote-new', kind: 'flow'}]
};
const result = merge(base, local, remote);
console.log(JSON.stringify(result));
'''
        )
        nodes = {item["id"]: item for item in data["canvas"]["nodes"]}
        self.assertIn("local-new", nodes)
        self.assertIn("remote-new", nodes)
        self.assertEqual(len({item["displayNumber"] for item in nodes.values()}), 4)
        self.assertEqual(data["canvas"]["connections"][0]["id"], "edge-1")

    def test_numbering_preserves_existing_values_and_allocates_monotonically(self):
        data = run_node(
            r'''
const {assignDisplayNumbers, allocateDisplayNumber} = require('./static/js/canvas-sync.js');
const canvas = assignDisplayNumbers({
  nextNodeNumber: 4,
  nodes: [
    {id: 'stable', displayNumber: 2},
    {id: 'duplicate', displayNumber: 2},
    {id: 'missing'}
  ]
});
const allocated = allocateDisplayNumber(canvas);
console.log(JSON.stringify({
  numbers: canvas.nodes.map(node => [node.id, node.displayNumber]),
  allocated,
  nextNodeNumber: canvas.nextNodeNumber
}));
'''
        )
        self.assertEqual(data["numbers"], [["stable", 2], ["duplicate", 4], ["missing", 5]])
        self.assertEqual(data["allocated"], 6)
        self.assertEqual(data["nextNodeNumber"], 7)


if __name__ == "__main__":
    unittest.main()
