"""Layout the engineering overview; SVG coordinates keep boundaries and arrows readable."""
from html import escape
from pathlib import Path

W,H=2240,1990
parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="title desc">',
'<title id="title">Clinical EHR harness: implemented architecture</title>',
'<desc id="desc">One human question enters a bounded LangGraph model-tool loop. Read-only MCP tools retrieve evidence from one FHIR backend. Model policy, harness state, human browsing, voice and audit are separated. Amber annotations identify engineering decisions.</desc>',
'<defs><marker id="arrow" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto-start-reverse"><path d="M0,0 L9,4.5 L0,9" fill="context-stroke"/></marker></defs>',
'<rect width="100%" height="100%" fill="#f7f9fc"/>',
'<style>text{font-family:Arial,Helvetica,sans-serif;fill:#203349}.title{font-size:33px;font-weight:700}.subtitle{font-size:19px;fill:#61738a}.box-title{font-size:22px;font-weight:700}.body{font-size:19px}.tag{font-size:15px;font-weight:700;letter-spacing:.7px}.edge-label{font-size:16px;paint-order:stroke;stroke:#f7f9fc;stroke-width:7px;stroke-linejoin:round}.arrow{fill:none;stroke-width:2.4;marker-end:url(#arrow)}</style>']
colors={'host':('#e9f2fc','#7f9ebd'),'policy':('#f0eafa','#a68bc4'),'world':('#e7f3ef','#78a79e'),'review':('#fff3d9','#c3a257'),'neutral':('#f0f3f7','#a9b8c8')}
def text(x,y,s,cls='body',fill=None):
 parts.append(f'<text x="{x}" y="{y}" class="{cls}"'+(f' style="fill:{fill}"' if fill else '')+f'>{escape(s)}</text>')
def box(x,y,w,h,title,tag,lines,kind='host',dashed=False):
 bg,stroke=colors[kind]
 parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{bg}" stroke="{stroke}" stroke-width="1.6"'+(' stroke-dasharray="7 5"' if dashed else '')+'/>')
 text(x+22,y+29,tag,'tag',stroke);text(x+22,y+61,title,'box-title')
 for i,line in enumerate(lines):text(x+22,y+96+27*i,line)
def edge(coords,label=None,lx=0,ly=0,color='#60758a'):
 parts.append('<polyline class="arrow" points="'+' '.join(f'{x},{y}' for x,y in coords)+f'" stroke="{color}"'+(' marker-start="url(#arrow)"' if color=='#916aae' else '')+'/>')
 if label:text(lx,ly,label,'edge-label',color)
text(60,60,'Clinical EHR harness — implemented architecture','title')
text(60,96,'Code review · 4 December 2026   |   Default compact profile   |   One question per session','subtitle')
parts.append('<rect x="600" y="740" width="1040" height="790" rx="16" fill="#f0f6fd" stroke="#5387b3" stroke-width="2.5"/>')
text(622,774,'LANGGRAPH HARNESS  ·  finite-state controller','tag','#426f96')
box(60,150,480,230,'Clinician + EMR browser','HUMAN TOUCH POINT',[
 'Select chart → browse → ask → review',
 'One question and one final answer',
 '147 charts; shared clinical sections',
 'No human approval between tool calls'])
box(600,150,480,230,'ConsultationEngine.run()','CONTROLLER / SESSION BOUNDARY',[
 'Browser worker or headless CLI',
 'Pin bundle, hash, config and question',
 'Inject policy, provider and MCP session',
 'One active run per Workspace'])
box(1160,150,480,230,'SerialPolicy.decide()','D5 · AGENT POLICY · REACT-STYLE',[
 'Choose next tool / finish / answer',
 'Default: gpt-6-luna; effort = none',
 'Uses delivered evidence, not full chart',
 'No planner, critic or expert agents'],'policy')
box(1720,150,460,230,'ConsultationState','STATE OWNERSHIP',[
 'messages · actions · model_calls',
 'pending_call · answer · route · stop_reason',
 'Fresh state for every question',
 'No checkpointer or resumable run'],'neutral')
box(60,450,480,230,'Human chart browsing','SEPARATE READ MODEL',[
 'GET /api/chart → FhirAccess.chart()',
 'Loads complete chart; follows pages',
 'Independent of the eight-action limit',
 'Does not populate agent messages'],'host')
box(600,450,480,230,'Initial candidate context','D1 · CONTEXT ASSEMBLY',[
 'System prompt + clinician question',
 'Patient reference + snapshot scope',
 'API guide + tool schemas + allowance',
 'Optional counts and instruction skills'])
box(1160,450,480,230,'ChatModel.prepare / complete','MODEL PROVIDER ADAPTER',[
 'OpenAI Responses; store = false',
 'Normalize text and function calls',
 'Check provider status + model identity',
 'Key stays in host request headers'],'policy')
box(1720,450,460,230,'BudgetController','D3 / D4 · ADJUSTMENT POINT',[
 '8 tool attempts; ≤9 model calls',
 '512 intermediate / 1,024 final tokens',
 '32,768 → 65,536 byte-based estimate',
 '180 s wall allowance; tools ≤20 s'],'review')
box(60,770,480,250,'Context and retrieval','D2 / D3 · ADJUSTMENT POINTS',[
 'Byte estimate, no history eviction',
 'FHIR + source extensions add volume',
 'Optional type counts off by default',
 'Pages: 1–10 resources; no _sort',
 'Medication search lacks drug-name filter'],'review')
box(680,830,400,170,'model node','POLICY INVOCATION',[
 'Check time + context fit',
 '512 tokens; one serial tool call',
 'Route: tool / final / done'])
box(1160,830,400,170,'chart_tool node','COUNTED ACTION',[
 'Increment actions, even if invalid',
 'Call one MCP tool',
 'Keep tool-call / result pairing'])
box(1160,1130,400,170,'ObservationRenderer + fit check','D3 · ALL OR NOTHING',[
 'Compact search or raw FHIR',
 'Otherwise withhold whole result',
 'Append limitation; go to final'],'review')
box(680,1330,400,170,'final_answer node','D6 · RESERVED SYNTHESIS',[
 'Same model adapter; tools off',
 'Allow 1,024 output tokens',
 'Still check context and time'])
box(60,1090,480,230,'ToolRegistry + profile','HOST CONFIGURATION',[
 'Versioned schemas and permissions',
 'Presets bind one scoped operation',
 'Instruction skills share the same loop',
 'No KB or clinical subagents enabled'],'host')
box(1720,800,460,200,'ChartTools → MCP server','PROTOCOL ADAPTER · STDIO',[
 'Client: tool name + schema checks',
 'Fresh process; own counter + deadline',
 'search / read / next_page / capabilities',
 'finish_retrieval is host-local'],'world')
box(1720,1070,460,230,'FhirAccess.execute()','SCOPED READ-ONLY GATEWAY',[
 'Explicit patient; allowed types/params',
 'Read IDs belong to fixed snapshot',
 'Next URL issued in this run only',
 'GET only; no includes/chained queries'],'world')
box(1720,1380,460,200,'HAPI FHIR R4 · :8088','WORLD STATE · CONNECTOR A',[
 '147 charts / 11,743 source resources',
 'One common backend',
 'Frozen clinical state; no time advance',
 'No orders or treatment execution'],'world')
box(1720,1660,460,220,'Response integrity gate','OBSERVATION BOUNDARY',[
 'Check identity, type and source fields',
 'Reject foreign/changed/extra content',
 'Return FHIR + decoded UTF-8 notes',
 'Full HTTP audit remains host-side'],'world')
box(60,1390,480,250,'Independent voice adapter','PORTS AND ADAPTERS',[
 'Microphone → audio-only transcription',
 'gpt-4o-mini-transcribe; no chart context',
 'Human reviews draft before Send',
 'No automatic consultation on recording',
 'Read aloud uses a local browser voice'],'neutral')
box(600,1660,480,220,'Answer and close','HUMAN REVIEW',[
 'Direct text answer may end at 512 tokens',
 'Reserved final call allows 1,024 tokens',
 'Close MCP; release active-run lock',
 'New question starts a fresh session'])
box(1160,1660,480,220,'RunLog + browser activity','OBSERVABILITY / EVENT LOG',[
 'Requests, responses, usage and versions',
 'Retrieved, prepared and sent evidence',
 'Local trace.jsonl and result.json',
 'No automatic replay or checkpoint'],'neutral')
edge([(540,265),(600,265)],'Send',548,248)
edge([(840,380),(840,450)])
edge([(840,680),(840,830)])
edge([(1400,450),(1400,380)],'request / response',1416,420,'#916aae')
edge([(1000,830),(1000,715),(1280,715),(1280,680)],'call / return',1020,704,'#916aae')
edge([(1080,910),(1160,910)],'tool',1094,895)
edge([(1560,910),(1720,910)],'MCP tools/call',1580,893)
edge([(1950,1000),(1950,1070)])
edge([(1950,1300),(1950,1380)],'HTTP GET',1968,1345)
edge([(1950,1580),(1950,1660)],'response',1968,1623)
edge([(1720,1740),(1680,1740),(1680,1220),(1560,1220)],'validated result',1500,1605,'#177e6c')
edge([(1360,1000),(1360,1130)],'result / tool_error',1380,1068)
# Return to policy via clear channel between the nodes; one crossing is a non-junction.
edge([(1160,1190),(1110,1190),(1110,1030),(880,1030),(880,1000)],'fits; budget remains',710,1058,'#177e6c')
edge([(880,1000),(880,1330)],'finish_retrieval({})',690,1272)
edge([(1360,1300),(1360,1415),(1080,1415)],'limit / withheld',1140,1400)
edge([(880,1500),(880,1660)],'synthesized answer',898,1573)
edge([(680,910),(570,910),(570,1760),(600,1760)],'direct text',452,1705)
edge([(1080,1770),(1160,1770)],'log',1101,1755)
# Connector A avoids a page-spanning line across the orchestration path.
text(82,654,'A → same FHIR backend; separate observations','tag','#427b6e')
text(60,1740,'D7 · Failure branches: see loop detail','body')
text(60,1780,'D8 · Local checks and snapshot allowlists','body')
text(60,1810,'No user accounts or RBAC','body')
text(60,1850,'MCP is a tool boundary, not an OS sandbox','body')
text(60,1932,'Green: evidence feedback   Purple: model boundary   Amber: review points   Arrows crossing are not joins','subtitle')
parts.append('</svg>')
Path('docs/diagrams/harness-technical.svg').write_text('\n'.join(parts))
