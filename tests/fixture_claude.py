#!/usr/bin/env python3
"""TEST FIXTURE ONLY; not Claude Code. Emulates its stream-json print mode."""
import json
import os
import sys

args=sys.argv[1:]
if args[:2]==['auth','status']:
    print(json.dumps({'loggedIn':not os.environ.get('FILM_FIXTURE_CLAUDE_LOGGED_OUT'),
                      'authMethod':'fixture','apiProvider':'firstParty'}))
    raise SystemExit(0)
record=os.environ.get('FILM_FIXTURE_CLAUDE_ARGS')
if record:
    with open(record,'a') as handle: handle.write(json.dumps(args)+'\n')
assert args[:5]==['-p','--input-format','stream-json','--output-format','stream-json'], args
assert '--strict-mcp-config' in args and '--permission-prompt-tool' in args
mcp=json.loads(args[args.index('--mcp-config')+1])['mcpServers']['filmeditor']
assert mcp['type']=='stdio' and mcp['args'][-1]=='--pin-project' and mcp['args'][0]=='-B'
session=args[args.index('--resume')+1] if '--resume' in args else 'fixture-session'
mode=args[args.index('--permission-mode')+1]
pending=[]

def emit(value): print(json.dumps(value),flush=True)
def success(ident,value): emit({'type':'control_response','response':{'subtype':'success','request_id':ident,'response':value}})
def result(subtype='success',is_error=False,text='done'):
    emit({'type':'result','subtype':subtype,'is_error':is_error,'result':text,'session_id':session,
          'usage':{'input_tokens':10,'cache_read_input_tokens':100,'cache_creation_input_tokens':5,'output_tokens':7,
                   'output_tokens_details':{'thinking_tokens':3}},
          'modelUsage':{'claude-fixture':{'contextWindow':1000000}},'permission_denials':[]})

def turn(text):
    emit({'type':'system','subtype':'init','session_id':session,'permissionMode':mode,
          'mcp_servers':[{'name':'filmeditor','status':os.environ.get('FILM_FIXTURE_CLAUDE_MCP','connected')}]})
    if 'SLOW' in text: return 'slow'
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'message_start','message':{'id':'msg-1',
          'usage':{'input_tokens':10,'cache_read_input_tokens':100,'cache_creation_input_tokens':5,'output_tokens':1}}}})
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'content_block_start','index':0,'content_block':{'type':'thinking','thinking':''}}})
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'content_block_delta','index':0,'delta':{'type':'thinking_delta','thinking':'DO NOT DISPLAY THIS'}}})
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'content_block_start','index':1,'content_block':{'type':'text','text':''}}})
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'content_block_delta','index':1,'delta':{'type':'text_delta','text':'Fixture '}}})
    emit({'type':'stream_event','parent_tool_use_id':None,'event':{'type':'content_block_delta','index':1,'delta':{'type':'text_delta','text':'Claude response.'}}})
    emit({'type':'assistant','parent_tool_use_id':None,'message':{'id':'msg-1','content':[{'type':'thinking','thinking':'DO NOT DISPLAY THIS'}]}})
    emit({'type':'assistant','parent_tool_use_id':None,'message':{'id':'msg-1','content':[{'type':'text','text':'Fixture Claude response.'}]}})
    emit({'type':'assistant','parent_tool_use_id':None,'message':{'id':'msg-1','content':[{'type':'tool_use','id':'tool-1','name':'mcp__filmeditor__film_assets','input':{}}]}})
    emit({'type':'assistant','parent_tool_use_id':'tool-9','message':{'id':'sub-1','content':[{'type':'text','text':'SUBAGENT TEXT HIDDEN'}]}})
    emit({'type':'user','parent_tool_use_id':None,'message':{'role':'user','content':[{'type':'tool_result','tool_use_id':'tool-1','content':'[]'}]}})
    if 'ASK' in text:
        pending.append('ask')
        emit({'type':'control_request','request_id':'cli-ask','request':{'subtype':'can_use_tool','tool_name':'AskUserQuestion',
              'input':{'questions':[{'question':'Which aspect ratio?','header':'Format','multiSelect':False,
                                     'options':[{'label':'9:16','description':'Reel'},{'label':'16:9','description':'Wide'}]}]}}})
        return 'waiting'
    if 'BASH' in text:
        pending.append('bash')
        emit({'type':'control_request','request_id':'cli-bash','request':{'subtype':'can_use_tool','tool_name':'Bash','input':{'command':'ls exports'}}})
        return 'waiting'
    if 'FAIL' in text:
        result('error_during_execution',True,'Fixture failure')
        return 'done'
    result()
    return 'done'

for line in sys.stdin:
    message=json.loads(line)
    kind=message.get('type')
    if kind=='control_request':
        request=message['request']; ident=message['request_id']
        if request['subtype']=='initialize':
            success(ident,{'models':[{'value':'default','resolvedModel':'claude-fixture','displayName':'Default','supportsEffort':True,
                                      'supportedEffortLevels':['low','high']},
                                     {'value':'haiku','resolvedModel':'claude-fixture-small','displayName':'Haiku','supportsEffort':False}],
                           'account':{'tokenSource':'fixture','apiProvider':'firstParty'}})
        elif request['subtype']=='interrupt':
            success(ident,{})
            result('error_during_execution',True,'interrupted')
        else:
            emit({'type':'control_response','response':{'subtype':'error','request_id':ident,'error':'unsupported'}})
    elif kind=='control_response':
        response=message['response']['response']
        if pending and pending[-1]=='ask':
            pending.pop()
            emit({'type':'assistant','parent_tool_use_id':None,'message':{'id':'msg-2','content':[{'type':'text','text':'Answer: '+json.dumps(response.get('updatedInput',{}).get('answers',{}))}]}})
            result()
        elif pending and pending[-1]=='bash':
            pending.pop()
            emit({'type':'assistant','parent_tool_use_id':None,'message':{'id':'msg-3','content':[{'type':'text','text':'Bash '+response['behavior']}]}})
            result()
    elif kind=='user':
        content=message['message']['content']
        text=' '.join(block.get('text','') for block in content if block.get('type')=='text')
        if any(block.get('type')=='image' for block in content):
            text+=' IMAGE'
        turn(text)
