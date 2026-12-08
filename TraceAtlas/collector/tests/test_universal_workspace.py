"""Same adapter contract for flat projects, nested packages and unrelated roots."""
import json
from pathlib import Path
import subprocess

import pytest

from traceatlas.bundle_adapter import build_group3_bundle
from traceatlas.codex_sessions import sync_workspace_sessions, _norm_dir
from traceatlas.files import allowed, scan
from traceatlas.orchestration import literal_calls, result_envelopes
from traceatlas.pytest_static import resolve_module_path
from traceatlas.store import Store
from traceatlas.verification import is_test_path


def test_module_resolution_uses_nearest_root_and_rejects_local_ambiguity():
    paths={'services/backend/pkg/core.py','other/pkg/core.py','pkg/core.py'}
    assert resolve_module_path('pkg.core',0,'services/backend/tests/test_core.py',paths)=='services/backend/pkg/core.py'
    assert resolve_module_path('pkg.core',0,'tests/test_core.py',paths)=='pkg/core.py'
    assert resolve_module_path('pkg.core',0,'services/backend/tests/test_core.py',paths|{'services/backend/src/pkg/core.py'}) is None


def test_production_names_are_not_test_cases():
    for path in ['src/test-evidence.js','src/test-island-clusters.js','fixtures/demo/engine.py','docs/Test.md','Assets/MainMapTest.unity']:
        assert not is_test_path(path)
    for path in ['pkg/tests/test_core.py','pkg/tests/test_data.cjs','pkg/tests/gui_smoke.py','src/core.test.ts','Assets/Editor/SceneVerification.cs']:
        assert is_test_path(path)


def test_literal_orchestration_is_not_evaluated_or_read_from_strings():
    source='text(await tools.exec_command({cmd:"pytest -v",workdir:"C:/nested"}));'
    assert literal_calls(source)[0]['workdir']=='C:/nested'
    assert literal_calls('text('+json.dumps(source)+')')==[]
    assert literal_calls('tools.exec_command({cmd: variable, workdir: root})')==[]
    assert result_envelopes('Script completed\nOutput:\n'+json.dumps({'output':'1 passed','exit_code':0}))[0]['exit_code']==0


@pytest.mark.parametrize('nested',[False,True])
@pytest.mark.parametrize('streamed',[False,True])
def test_same_pipeline_flat_and_nested_with_delayed_orchestration(tmp_path,nested,streamed):
    project=tmp_path/'project';project.mkdir()
    prefix='apps/backend/' if nested else ''
    base=project/prefix;(base/'tests').mkdir(parents=True)
    (base/'pkg').mkdir()
    (base/'pkg/core.py').write_text('def choose():\n return True\n',encoding='utf-8')
    (base/'tests/test_core.py').write_text('from pkg.core import choose\ndef test_choose():\n assert choose()\n',encoding='utf-8')
    home=tmp_path/'codex';(home/'sessions').mkdir(parents=True)
    # A genuine cross-root command, with a file URI and an async exec cell.
    code='text(await tools.exec_command({cmd:"python -m pytest tests/test_core.py -v",workdir:'+json.dumps(base.as_uri())+'}));'
    records=[{'type':'session_meta','payload':{'id':'same-chat','cwd':str(tmp_path/'unrelated')}},
             {'type':'turn_context','payload':{'turn_id':'original-turn','cwd':str(tmp_path/'unrelated')}},
             {'type':'event_msg','payload':{'type':'user_message','turn_id':'original-turn','message':'Run checks'}},
             {'type':'response_item','payload':{'type':'custom_tool_call','name':'exec','call_id':'wrapper','input':code}},
             {'type':'response_item','payload':{'type':'custom_tool_call_output','call_id':'wrapper','output':'Script running with cell ID cell-1\nOutput:\n'}},
             {'type':'response_item','payload':{'type':'function_call','name':'wait','call_id':'wait-1','arguments':json.dumps({'cell_id':'cell-1'})}},
             {'type':'response_item','payload':{'type':'function_call_output','call_id':'wait-1','output':'Script completed\nOutput:\n'+json.dumps({'output':'tests/test_core.py::test_choose PASSED\n1 passed in 0.01s','exit_code':0})}},
             {'type':'event_msg','payload':{'type':'agent_message','turn_id':'original-turn','message':'1 passed'}}]
    if streamed:
        records[6]['payload']['output']='Script completed\nOutput:\n'+json.dumps({'output':'tests/test_core.py::test_choose PASSED\n','session_id':42})
        records[7:7]=[
            {'type':'response_item','payload':{'type':'custom_tool_call','name':'exec','call_id':'poll','input':'text(await tools.write_stdin({session_id:42}));'}},
            {'type':'response_item','payload':{'type':'custom_tool_call_output','call_id':'poll','output':'Script completed\nOutput:\n'+json.dumps({'output':'1 passed in 0.01s','exit_code':0})}}
        ]
    path=home/'sessions/log.jsonl';path.write_text('\n'.join(json.dumps(r) for r in records)+'\n',encoding='utf-8')
    store=Store(project,project/'.traceatlas');sync_workspace_sessions(store,home)
    commands=store.events(event_type='tool.ended')
    assert len(commands)==1
    assert commands[0]['session_id']=='same-chat'
    assert commands[0]['turn_id']=='original-turn'
    assert _norm_dir(commands[0]['payload']['cwd'])==_norm_dir(base)
    assert sync_workspace_sessions(store,home)['ingested']==0
    bundle=build_group3_bundle(store)
    assert len(bundle['pytestDepth']['runs'])==1
    item=bundle['pytestDepth']['catalog'][0]
    assert item[0]==prefix+'tests/test_core.py::test_choose'
    assert prefix+'pkg/core.py' in item[2]
    assert any(r['target']==prefix+'pkg/core.py' for r in bundle['dataset']['references'])


def test_git_ignored_runtime_is_excluded_without_hardcoded_directory(tmp_path):
    subprocess.run(['git','init','-q',str(tmp_path)],check=True)
    (tmp_path/'.gitignore').write_text('any-generated-name/\n!keep.py\n',encoding='utf-8')
    (tmp_path/'any-generated-name').mkdir();(tmp_path/'any-generated-name/cache').write_text('cache')
    (tmp_path/'keep.py').write_text('x=1')
    store=Store(tmp_path,tmp_path/'.traceatlas')
    assert not allowed(store,'any-generated-name/cache')
    assert allowed(store,'keep.py')
    assert allowed(store,'any-generated-name/cache',{'respect_gitignore':False})
    scan(store)
    assert 'any-generated-name/cache' not in build_group3_bundle(store)['dataset']['mapFiles']


def test_rendered_powershell_launcher_preserves_inner_command():
    from traceatlas.codex_sessions import _command_string
    command = 'C:/Program Files/PowerShell/7/pwsh.exe -NoProfile -Command python -m pytest tests -v'
    assert _command_string(command) == 'python -m pytest tests -v'
    assert _command_string('Get-Content powershell.exe') == 'Get-Content powershell.exe'
    assert _command_string(['pwsh.exe', '-Command', 'python -m pytest -q']) == 'python -m pytest -q'


def test_orchestration_does_not_guess_multi_call_or_dynamic_sibling_order():
    a='text(await tools.exec_command({cmd:"pytest -v",workdir:"C:/project"}));'
    b='text(await tools.exec_command({cmd:"node --test",workdir:"C:/project"}));'
    assert literal_calls(a+b)==[]
    assert literal_calls(a+'text(await tools.exec_command(dynamicArgs));')==[]
    assert literal_calls(a+'text(await tools.exec_command({cmd: variable}));')==[]


def test_git_ignore_inherited_when_workspace_is_repo_subdirectory(tmp_path):
    subprocess.run(['git','init','-q',str(tmp_path)],check=True)
    (tmp_path/'.gitignore').write_text('**/generated-anywhere/\n',encoding='utf-8')
    project=tmp_path/'subproject';project.mkdir()
    (project/'generated-anywhere').mkdir()
    (project/'generated-anywhere/cache.py').write_text('cache=1')
    (project/'app.py').write_text('x=1')
    store=Store(project,project/'.traceatlas')
    assert not allowed(store,'generated-anywhere/cache.py')
    assert allowed(store,'app.py')
