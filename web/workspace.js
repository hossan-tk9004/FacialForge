'use strict';
// Facial Forge's original prototype layout, backed by the Loopcut-owned workspace.
const $ = id => document.getElementById(id);
const ANGLES = ['front','left_45','right_45','left_90','right_90'];
const OPPOSITE = {left_45:'right_45',right_45:'left_45',left_90:'right_90',right_90:'left_90'};
const LABELS = ['正面','左45°','右45°','左90°','右90°'];
const esc = x => String(x ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state=null, selected='Neutral', draft={}, profileDraft=null, editTimer=null, pendingEdits=Promise.resolve();
let lastDetail='', lastList='', batch=0, lastMeshes='', waiting=new Map(), transportOK=false;
const checkedExpressions = new Set();
let creditRecoveryPending=null,historyClearPending=false;
let meshReloadPending=false;
const pendingVersions=new Map();let versionRequestSerial=0;
const pendingButtons=new Map();
let lastTop='', inFlight=false, editsInFlight=0, usageRequested=false, workFolderDraft=null, pendingMirror=null;
const clientNotices=[];
let generationFoldProject=null;

document.title='Facial Forge — Blender / Loopcut Workspace';
document.querySelector('.header .hint').id='toolVersion';
function renderVersion(version){
  $('toolVersion').textContent=version?`v${version} · Blender / Loopcut Workspace`:'バージョン取得中…';
}
renderVersion();
document.querySelector('.header .badge').id='connectionBadge';
document.querySelector('.listPanel h2').id='poseListTitle';
$('neutralCaptureDetail').textContent='Blenderで5方向撮影';
$('neutralPreview').textContent='正面プレビュー';
$('neutralPreview').title='現在のBlenderシーンを選択中の撮影対象・範囲で正面から新規撮影して表示します。採用中のNeutral画像は変更しません。';
$('runModel').textContent='全表情の造形を開始';
$('runModel').disabled=true;
$('sendPrompt').textContent='送信（個別相談）';
$('sendPrompt').disabled=true;
const steerPrompt=document.createElement('button');
steerPrompt.type='button';
steerPrompt.className='smallbtn';
steerPrompt.textContent='送信（現在造形中の追加指示）';
steerPrompt.disabled=true;
$('sendPrompt').after(steerPrompt);
const consultationSettings=document.createElement('span');
consultationSettings.className='row';
consultationSettings.innerHTML='<label>相談モデル <select id="consultModel" aria-label="個別相談のモデル"></select></label><label>ウエイト <select id="consultEffort" aria-label="個別相談のウエイト"></select></label>';
$('savePrompt').after(consultationSettings);
const promptStatus=document.createElement('span');
promptStatus.className='hint';
promptStatus.setAttribute('role','status');
$('directPrompt').before(promptStatus);
const promptDrafts=new Map(), promptRequests=new Map(), promptJobs=new Map(), promptEdits=new Map();
let promptScope, promptSubmitting=false, savingConsultationSettings=false;
$('executionMode').innerHTML='<option value="loopcut" disabled>Loopcut標準Astra経路</option><option value="codex" selected>CODEXからBlenderMCP経路</option>';
$('captureUE').disabled=true;
$('captureUE').title='現在のUEレベルを閉じて撮影します。レベルの未保存の変更は破棄されます。';
let reportedUEError=null;
$('directPrompt').placeholder='Codexへの質問・相談を入力';
document.querySelector('.connections').id='usagePanel';
const usageRefresh=document.createElement('button');
usageRefresh.id='usageRefresh';usageRefresh.className='smallbtn';usageRefresh.type='button';usageRefresh.textContent='利用枠更新';
$('usagePanel').before(usageRefresh);
document.querySelector('#bottomDock section:first-child h2').textContent='▼ 実行ログ / Loopcut会話';
document.querySelector('#weightsSection h2').textContent='▼ モデリング時の指示（ウエイト）';
const selectableLog=$('systemLog');
selectableLog.tabIndex=0;
selectableLog.setAttribute('aria-label','実行ログ（選択してコピー可能）');
selectableLog.addEventListener('blur',renderLog);
selectableLog.addEventListener('keydown',event=>{
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='a'){
    event.preventDefault();window.getSelection().selectAllChildren(selectableLog);
  }
});
const logActions=document.createElement('div');logActions.className='row compact';
logActions.innerHTML='<button id="copyLog" class="smallbtn">ログをコピー</button><button id="saveLog" class="smallbtn">TXT保存</button><button id="resumeDot" class="smallbtn" hidden>Dotへの依頼を再開</button><button id="showDot" class="smallbtn" hidden>Dot画面を表示</button><span class="hint">選択中は表示更新を一時停止</span>';
selectableLog.after(logActions);
$('settingsFold').open=false;
const workFolderRow=document.createElement('div');
workFolderRow.className='field compact';workFolderRow.style.marginBottom='10px';
workFolderRow.innerHTML='<label for="workFolder">作業フォルダ</label><input id="workFolder" type="text" placeholder="フルパスを入力（例 D:\\FacialForgeProjects\\MyCharacter）"><button id="pickWorkFolder">フォルダを選択</button><button id="openWorkFolder">フォルダを開く</button>';
$('settingsFold').querySelector('.config').before(workFolderRow);
const folderHint=document.createElement('p');folderHint.className='hint';folderHint.id='workFolderHint';
workFolderRow.after(folderHint);
const workspaceRecoveryButton=document.createElement('button');
workspaceRecoveryButton.type='button';workspaceRecoveryButton.hidden=true;
workspaceRecoveryButton.textContent='作業フォルダを選び直す';
folderHint.after(workspaceRecoveryButton);
const folderHelp=document.createElement('p');folderHelp.className='hint';
folderHelp.textContent='前回の作業フォルダを記憶します。パス入力はEnterまたはフォーカスを外すと読み込み、保存された情報と実在するファイルに応じて表示を更新します。';
folderHint.after(folderHelp);

const generationStatus=document.createElement('div');generationStatus.id='generationStatus';
generationStatus.style.cssText='display:flex;align-items:center;gap:7px;flex:1 1 280px;min-width:230px';
generationStatus.innerHTML='<progress id="generationBar" max="1" value="0" style="width:110px;min-width:80px;accent-color:#72a7f3"></progress><span id="generationSpinner" class="forgeSpinner" role="img" aria-label="処理中" hidden></span><span id="generationLabel" class="status" role="status" aria-live="polite">画像生成：待機</span>';
$('generationFooter').append(generationStatus);
const photoDialog=document.createElement('dialog');photoDialog.id='photoDialog';
photoDialog.style.cssText='background:#162235;color:#e7edf7;border:1px solid #52769a;border-radius:8px;max-width:90vw;max-height:94dvh;padding:14px';
photoDialog.innerHTML='<div class="row spread"><strong id="photoTitle">画像確認</strong><button id="closePhoto">閉じる</button></div><img id="fullPhoto" alt="拡大画像" style="display:block;max-width:84vw;max-height:78dvh;object-fit:contain;margin:auto">';
document.body.append(photoDialog);$('closePhoto').onclick=()=>photoDialog.close();
const captureControls=document.createElement('div');captureControls.className='toolbar compact';
captureControls.innerHTML=`<span class="hint">チェックした全メッシュの合成バウンディングボックスで撮影</span><label>顔の正面軸 <select id="captureForward"><option value="NEG_Y">-Y</option><option value="POS_Y">+Y</option><option value="NEG_X">-X</option><option value="POS_X">+X</option></select></label><span id="captureLook" class="hint"></span>`;
$('neutralSection').insertBefore(captureControls,$('neutralAngles'));
const modelControls=document.createElement('div');
modelControls.innerHTML=`<div class="toolbar compact">
<label>主変形メッシュ <select id="deformPrimary"></select></label>
</div>
<div class="toolbar compact">
<label for="interruptedJobTarget">現在の中断ジョブ</label>
<select id="interruptedJobTarget" style="max-width:min(100%,420px)"></select>
<button id="resume" class="smallbtn">造形を再開</button>
<label class="hint" style="display:flex;align-items:center;gap:4px"><input id="autoCreditResume" type="checkbox">クレジットが回復したら自動実行</label><span id="autoCreditStatus" class="hint" role="status" aria-live="polite"></span>
</div>
<div id="discardJobControls" class="toolbar compact" style="display:none">
<button id="discardJob" class="smallbtn warn">中断ジョブを破棄</button>
<button id="discardAllJobs" class="smallbtn warn">すべての中断ジョブを破棄</button>
</div>
<div class="toolbar compact">
<button id="resumeSculptBatch" class="smallbtn" hidden>一括造形を続ける</button>
</div>
`;
$('modelFold').append(modelControls);
const style=document.createElement('style');style.textContent=`.image{cursor:zoom-in}.neutralAdjust{flex-wrap:wrap}.weightline{grid-template-columns:58px minmax(0,1fr) 40px}select.version{width:100%;margin-top:5px;font-size:10px}.header .badge.off{color:#ff8e8e;border-color:#bb5353}button:disabled{cursor:default}#captureLook{max-width:400px}.workspace{min-height:220px}.connections{overflow:auto}#modelFold{overflow:auto}`;document.head.append(style);
style.textContent+=`.poseItem.mirroredPose,.poseItem.mirroredPose.fullyApproved{border-color:#91d5ed;background:#203d4b}.poseItem.mirroredPose.active,.poseItem.mirroredPose.fullyApproved.active{border-color:#c5efff;background:#274c5d;box-shadow:inset 0 0 0 1px #91d5ed}.poseItem.mirroredPose small,.poseItem.mirroredPose.fullyApproved small{color:#b9e7f5}`;
style.textContent+=`.poseCheckRow{display:flex;align-items:center;gap:6px}.poseCheckRow .poseItem{flex:1;min-width:0}.poseCheckRow input,.poseCheckSpacer{margin:0;width:15px;flex:0 0 15px}.poseItem.active,.poseItem.fullyApproved.active,.poseItem.mirroredPose.active,.poseItem.mirroredPose.fullyApproved.active{outline:3px solid #ffc45c;outline-offset:-5px}`;
style.textContent+=`.reviewPhoto{position:relative;width:100%;aspect-ratio:1.25;background:#243348;border-radius:4px;overflow:hidden}.reviewPhoto img.image,.referenceFrame img.image{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}.imageLoadMessage{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:6px;font-size:11px;color:#a9c1df}.imageLoadMessage[hidden]{display:none}#sculptBatchBar[hidden]{display:none}.referenceThumb{display:flex;align-items:center;gap:6px;font-size:10px;color:#94a8c1;margin-bottom:6px}.referenceFrame{position:relative;flex:0 0 64px;width:64px;height:64px;overflow:hidden;background:#243348;border-radius:4px}.referenceFrame .imageLoadMessage{flex-direction:column;gap:2px;font-size:10px;text-align:center}.forgeSpinner{display:inline-block;width:15px;height:15px;flex:0 0 15px;border:2px solid #435875;border-top-color:#80b9ff;border-radius:50%;animation:forgeSpin .8s linear infinite}.forgeSpinner[hidden]{display:none}@keyframes forgeSpin{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.forgeSpinner{animation-duration:2s}}`;
style.textContent+=`.editTopGrid{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(390px,1fr);gap:12px;align-items:stretch}.promptColumn{display:flex;flex-direction:column;gap:6px;min-width:0}.promptColumn>label{font-size:11px;color:#b4c5dd}.promptColumn #generationNote{flex:1;min-height:130px;resize:vertical;font-size:12px}.modelChoices{gap:6px;font-size:11px}.batchColumn{display:flex;flex-direction:column;gap:5px;min-width:0}.batchRow{display:grid;grid-template-columns:minmax(140px,.9fr) minmax(220px,1.2fr);gap:8px;align-items:end}.batchRow>label{display:flex;align-items:center;gap:4px;font-size:11px;white-space:nowrap}.batchRow #batchSelect{flex:1;width:auto}.batchRow button{width:100%;font-size:12px}.batchInput{display:flex;flex-direction:column;gap:3px;font-size:11px}.batchInput input{width:100%}.optionRow{align-items:start;font-size:11px}.batchOptions{display:flex;flex-direction:column;gap:4px}.batchOptions label{display:flex;align-items:flex-start;gap:3px}.batchOptions input{flex:none}.allBatchButton{background:#a56124;border-color:#c48745}.allBatchButton:hover{background:#bd7730}.generationFooter{border-top:1px solid #33485f;margin-top:8px;padding-top:6px;flex-wrap:nowrap}.approvalSummary{flex:none;display:flex;align-items:center;gap:7px;padding:0 0 8px}.approvalSummary #countLabel{white-space:nowrap;flex:none}.approvalSummary .progress{flex:1;width:auto;max-width:none;min-width:0}.poseApproval{flex:1;min-width:0}.poseApproval .progress{width:100%;min-width:0;margin-top:5px;height:5px}.poseApproval .bar{background:#45b58c}.poseItem.fullyApproved{border-color:#45b58c;background:#14392f}.poseItem.fullyApproved.active{border-color:#69e5b4;background:#205244;box-shadow:inset 0 0 0 1px #69e5b4}.poseItem.fullyApproved small{color:#a7e5cc}.listPanel>h2,.listPanel>.toolbar{flex:none}#poseActions{margin:6px 0}body #upperStage>#editFold{flex-basis:490px!important;min-height:490px!important}@media(max-width:900px){.editTopGrid{grid-template-columns:1fr}.promptColumn #generationNote{min-height:95px}.generationFooter{flex-wrap:wrap}body #upperStage>#editFold{flex-basis:690px!important;min-height:690px!important}}@media(max-width:500px){.batchRow{grid-template-columns:1fr}.batchRow>span:empty{display:none}.optionRow>span{margin-bottom:3px}}`;
style.textContent+=`.generationControlsFold>summary{cursor:pointer;user-select:none;font-weight:600;padding:2px 0 7px;color:#b4c5dd}.generationControlsFold:not([open])>summary{padding-bottom:2px}body #upperStage>#editFold:has(#generationControlsFold:not([open])){flex-basis:350px!important;min-height:350px!important}`;
// Override historical :has() rules in the prototype; otherwise the upper pane shrinks to zero.
style.textContent+=`body .shell>#upperStage#upperStage{flex:0 0 var(--upper-height)!important;height:var(--upper-height)!important;overflow-y:auto!important}body #upperStage>#editFold{flex-grow:1!important;flex-shrink:0!important}body #upperStage>#editFold>.workspace{min-height:220px!important}body .shell>.bottom#bottomDock{flex:0 0 var(--dock-height)!important;height:var(--dock-height)!important}body .shell{height:calc(100dvh - 43px)!important;min-height:500px!important}`;
// Reserve just one heading row for the two lower panes at their minimum size.
style.textContent+=`body .shell>#modelResize,body .shell>#dockResize{height:20px!important;min-height:20px!important;flex:0 0 20px!important;line-height:18px;font-size:10px}body .shell>#modelFold{min-height:34px!important}body .shell>#bottomDock{min-height:42px!important}body .shell>#modelFold.headingOnly{overflow:hidden!important;padding:4px 9px!important}#modelFold.headingOnly>.sectionHeading{line-height:18px;padding:2px 6px;margin:0;white-space:nowrap}#modelFold.headingOnly>:not(.sectionHeading){display:none!important}body .shell>#bottomDock.headingOnly{overflow:hidden!important;padding:4px 12px!important}#bottomDock.headingOnly>.panel{overflow:hidden}#bottomDock.headingOnly>.panel>:not(h2){display:none!important}#bottomDock.headingOnly h2{white-space:nowrap;margin:0}`;
let upperHeight=Math.max(350,Math.floor(innerHeight*.62)),dockHeight=Math.max(110,Math.floor(innerHeight*.17));
function sizes(){
  const shell=document.querySelector('.shell');
  const budget=shell.clientHeight-$('modelResize').getBoundingClientRect().height-$('dockResize').getBoundingClientRect().height;
  const upperMin=120,modelMin=34,dockMin=42;
  dockHeight=Math.max(dockMin,Math.min(dockHeight,budget-upperMin-modelMin));
  upperHeight=Math.max(upperMin,Math.min(upperHeight,budget-dockHeight-modelMin));
  document.documentElement.style.setProperty('--upper-height',upperHeight+'px');
  document.documentElement.style.setProperty('--dock-height',dockHeight+'px');
  const modelCompact=budget-upperHeight-dockHeight<=modelMin+1;
  $('modelFold').classList.toggle('headingOnly',modelCompact);
  $('bottomDock').classList.toggle('headingOnly',dockHeight<=dockMin+1);
  if(modelCompact)$('modelFold').scrollTop=0;
  if(dockHeight<=dockMin+1)$('bottomDock').scrollTop=0;
}
sizes();window.addEventListener('resize',sizes);

function renderLog(){
  const progress=state?.generationProgress;
  const active=progress?.status==='running'&&progress.dot_run;
  $('resumeDot').hidden=!(active&&progress.dot_dispatch_stage==='not_sent');
  $('showDot').hidden=!(active&&['login_required','destination_required','conversation_required'].includes(progress.dot_dispatch_stage));
  const log=$('systemLog');
  const selection=window.getSelection();
  if(selection&&!selection.isCollapsed&&(log.contains(selection.anchorNode)||log.contains(selection.focusNode)))return;
  const chat=state?.chat?.items?.map(i=>`[${i.kind}] ${i.text||i.summary||i.output||i.error||''}`).join('\n')||'';
  const lines=[...clientNotices.map(notice=>notice.line),...(state?.logs||[])];
  const logText=lines.join('\n')+'\n\n'+chat;
  if(log.textContent===logText)return;
  const attention=new Set(state?.attentionLogs||[]);
  const fragment=document.createDocumentFragment();
  for(const [index,line] of lines.entries()){
    if(index)fragment.append('\n');
    const row=document.createElement('span');
    row.textContent=line;
    if(attention.has(line))row.style.color='#ffe066';
    fragment.append(row);
  }
  fragment.append('\n\n'+chat);
  const scroll=log.scrollTop;
  log.replaceChildren(fragment);
  log.scrollTop=scroll;
}
function notify(message){
  const text=message instanceof Error?message.message:message;
  if($('workspaceRecovery')?.open)$('workspaceRecoveryError').textContent=text;
  if(message?.logged||clientNotices[0]?.text===text)return;
  clientNotices.unshift({text,line:new Date().toLocaleTimeString()+'  '+text});
  clientNotices.length=Math.min(clientNotices.length,20);
  renderLog();
}
async function rawCommand(body,switching=false){
  if(state?.characterScope&&body.character_scope===undefined)body={...body,character_scope:state.characterScope};
  const response=await fetch('api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),
    signal:switching||body.action==='edit'?AbortSignal.timeout?.(15000):undefined});
  if(!response.ok)throw Error('Loopcutへの接続に失敗しました: '+response.status);
  const {command_id}=await response.json();
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{waiting.delete(command_id);reject(Error('処理の応答待ちです。ログと実行状態を確認してください（撮影中は画面更新が止まる場合があります）'));},180000);
    waiting.set(command_id,{resolve,reject,timer,switching,action:body.action});
  });
}
function queueEdit(body){
  const character_scope=state?.characterScope;
  editsInFlight++;
  const operation=pendingEdits.then(()=>rawCommand({action:'edit',...body,character_scope}));
  pendingEdits=operation.catch(()=>{});
  operation.then(()=>editsInFlight--,()=>editsInFlight--);
  operation.catch(notify);
  return operation;
}
function configEdit(key,value){draft[key]=value;if(state)state.config[key]=value;clearTimeout(editTimer);editTimer=setTimeout(flush,450);}
function profileEdit(){clearTimeout(editTimer);editTimer=setTimeout(flush,450);}
function flush(){
  clearTimeout(editTimer);
  const config=draft;draft={};const profile=profileDraft;profileDraft=null;
  if(Object.keys(config).length||profile){
    // Recover the chain after a rejected edit; explicit operations still see their errors.
    pendingEdits=pendingEdits.catch(()=>{});
    return queueEdit({config,...(profile?{pose:profile.pose,profile:profile.value}:{})});
  }
  return pendingEdits;
}
const workspaceLoading=$('workspaceLoading');
workspaceLoading.oncancel=event=>event.preventDefault();
style.textContent+=`
#workspaceLoading{width:min(360px,90vw);padding:22px 26px;border:1px solid #526988;border-radius:12px;background:#152135;color:#edf4ff;box-shadow:0 14px 48px #060c1b66;text-align:center;cursor:wait}
#workspaceLoading::backdrop{background:rgba(217,225,236,.23);cursor:wait}
#workspaceLoading strong{display:flex;align-items:center;justify-content:center;gap:10px;font-size:15px}
#workspaceLoadingTarget:not(:empty){margin-top:9px;color:#bed5f4;overflow-wrap:anywhere}
#workspaceLoading progress{display:block;width:100%;height:6px;margin-top:16px;accent-color:#73aaff}
body:has(#workspaceLoading[open]){overflow:hidden}
@media(prefers-reduced-motion:no-preference){
  #workspaceLoading:not([open]),#workspaceLoading:not([open])::backdrop{opacity:0}
  #workspaceLoading,#workspaceLoading::backdrop{transition:opacity .12s,display .12s allow-discrete,overlay .12s allow-discrete}
}
`;
function loadingStage(title,name=''){
  $('workspaceLoadingTitle').textContent=title;
  $('workspaceLoadingTarget').textContent=name;
  if(!workspaceLoading.open)workspaceLoading.showModal();
}
function workspaceImages(){
  const images=[...$(selected==='Neutral'?'neutralAngles':'reviewAngles').querySelectorAll('img')];
  const list=$('poseList'), bounds=list.getBoundingClientRect();
  for(const img of list.querySelectorAll('img')){
    const rect=img.getBoundingClientRect();
    if(rect.height && rect.bottom>Math.max(0,bounds.top) && rect.top<Math.min(innerHeight,bounds.bottom))images.push(img);
  }
  return images;
}
async function waitForWorkspaceImages(){
  loadingStage('表情画像を読み込み中…',state.config.characterName);
  const seen=new Set();
  let timer;
  const timeout=new Promise(resolve=>{timer=setTimeout(()=>resolve(false),20000);});
  try{
    // A newer snapshot can replace the cards while a previous image is decoding.
    for(;;){
      const images=workspaceImages().filter(img=>!seen.has(img));
      if(!images.length)break;
      const ready=Promise.all(images.map(img=>{
        seen.add(img);
        return img.decode().catch(()=>{}); // The individual card displays its own load error.
      })).then(()=>true);
      if(!await Promise.race([ready,timeout])){
        notify('画像の読み込みに時間がかかっています。残りの画像は引き続き読み込みます。');
        break;
      }
      await afterButtonPaint();
    }
  }finally{clearTimeout(timer);}
}
async function act(action,extra={}){
  if(state?.projectStatus?.status==='missing'&&!['pick_work_folder','open_default_workspace','set_work_folder'].includes(action)){
    notify('作業フォルダを選択してください');return false;
  }
  if(pendingMirror){notify('反転処理の完了を待ってください');return false;}
  const mirror=['mirror','flip_angle','mirror_shape'].includes(action);
  if(mirror){pendingMirror={operation:action,operation_id:crypto.randomUUID(),status:'running',total:action==='mirror'?5:1,completed:0,requests:0,failed:0,cancelled:0};renderStatus();}
  const pose=selected, folder=workFolderDraft;
  const character_scope=state?.characterScope;
  const switching=['select_character','create_character','duplicate_character','set_work_folder','pick_work_folder','open_default_workspace'].includes(action);
  if(switching&&workspaceLoading.open)return false;
  const autoApply=['preview','capture','generate','generate_all','regenerate','prompt','prompt_checked','prepare_sculpt','sculpt','derive_mouth_close','prepare_sculpt_all','sculpt_all','apply_revision','clear_shape_history','reload_shapes','mirror','flip_angle','open_work_folder','reset_modeling_instructions','rig_start','rig_prompt','mirror_shape'].includes(action);
  try{
    if(switching){
      loadingStage(action==='pick_work_folder'?'作業フォルダを選択・読み込み中…':
        action==='duplicate_character'?'キャラクターを複製中…':
        extra.name?'キャラクターを読み込み中…':'作業フォルダを読み込み中…',extra.name);
      await afterButtonPaint();
    }
    if(state?.projectStatus?.status!=='missing')await flush();
    const command={action,pose,...extra,...(mirror?{operation_id:pendingMirror.operation_id}:{}),...(autoApply&&folder!==null?{work_folder:folder}:{})};
    const result=await rawCommand({...command,...(character_scope?{character_scope}:{})},switching);
    if(switching && (action!=='pick_work_folder'||state.characterScope!==character_scope))await waitForWorkspaceImages();
    if(result?.existingCharacter)window.alert('既存のキャラフォルダを選択しました');
    if((autoApply||action==='set_work_folder')&&folder===workFolderDraft){workFolderDraft=null;$('workFolder').value=state.config.workFolder||'';}
    return true;
  }
  catch(e){
    if(action==='set_work_folder'&&folder===workFolderDraft){
      workFolderDraft=null;
      $('workFolder').value=state.config.workFolder||'';
    }
    notify(e);return false;
  }
  finally{
    if(switching)workspaceLoading.close();
    if(mirror){pendingMirror=null;renderStatus();}
  }
}
function download(name,body,type='text/plain'){
  const url=URL.createObjectURL(new Blob([body],{type}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function photo(url,label){return url?`<img class="image" decoding="async" src="${esc(url)}" alt="${esc(label)}" data-full="${esc(url)}">`:'<div class="notready image">未出力</div>';}
function reviewPhoto(url,angle){
  return `<div class="reviewPhoto" data-image-angle="${esc(angle)}" aria-busy="${!!url}">${reviewPhotoContents(url,angle)}</div>`;
}
function reviewPhotoContents(url,angle){
  return url?`<span class="imageLoadMessage" role="status"><span class="forgeSpinner" aria-hidden="true"></span>読み込み中</span><img class="image" decoding="async" style="visibility:hidden" data-review-src="${esc(url)}" alt="${esc(angle)}" data-full="${esc(url)}">`:'<span class="imageLoadMessage">未出力</span>';
}
function initReviewPhotos(root=$('reviewAngles')){
  root.querySelectorAll('img[data-review-src]').forEach(img=>{
    if(img.dataset.imageBound)return;img.dataset.imageBound='1';
    const frame=img.closest('.reviewPhoto,.referenceFrame'),message=frame.querySelector('.imageLoadMessage');
    const current=()=>img.isConnected&&frame.querySelector('img')===img;
    img.onload=()=>{if(!current())return;img.style.visibility='visible';message.hidden=true;frame.setAttribute('aria-busy','false');};
    img.onerror=()=>{if(!current())return;img.style.visibility='hidden';message.hidden=false;message.textContent=frame.dataset.referenceAngle?'読込エラー':'画像を読み込めませんでした。↻で再試行';frame.setAttribute('aria-busy','false');};
    img.src=img.dataset.reviewSrc;
    if(img.complete&&img.naturalWidth>0)img.onload();
  });
}
function updateReferencePhotos(){
  const root=$('reviewAngles');
  if(root.dataset.pose!==selected)return;
  let changed=false;
  root.querySelectorAll('[data-reference-angle]').forEach(frame=>{
    const angle=frame.dataset.referenceAngle;
    const url=state.referenceImages?.[angle];
    const waiting=state.referenceImages===null;
    const key=waiting?'waiting':url||'';
    if(frame.dataset.source===key)return;
    frame.dataset.source=key;
    frame.setAttribute('aria-busy',String(waiting||!!url));
    frame.innerHTML=url?reviewPhotoContents(url,'MetaHuman '+LABELS[ANGLES.indexOf(angle)]):
      waiting?'<span class="imageLoadMessage" role="status">読み込み中</span>':
        '<span class="imageLoadMessage">画像なし</span>';
    initReviewPhotos(frame);
    changed=true;
  });
  if(changed)initPhotos();
}
function updateReviewCards(){
  if($('reviewAngles').dataset.pose!==selected)return;
  const profile=state.reviews[selected];if(!profile)return;
  $('reviewAngles').querySelectorAll('[data-review-angle]').forEach(card=>{
    const a=card.dataset.reviewAngle,row=profile.views[a],version=row.versions.find(v=>v.id===row.selected);
    const frame=card.querySelector('.reviewPhoto');
    const imageKey=JSON.stringify([row.selected,version?.url]);
    if(frame.dataset.imageKey!==imageKey){
      frame.dataset.imageKey=imageKey;frame.innerHTML=reviewPhotoContents(version?.url,a);frame.setAttribute('aria-busy',String(!!version?.url));initReviewPhotos(frame);initPhotos();
    }
    card.classList.toggle('approved',row.status==='approved');card.classList.toggle('feedback',row.status==='feedback');
    card.querySelector('[data-review-status]').textContent=pendingVersions.has(selected+'|'+a)?'切替中':row.status==='approved'?(row.approval_inheritance?'✓ 連動承認':'✓ 承認'):row.status==='feedback'?'要修正':'未承認';
    const menu=card.querySelector('select[data-history-angle]');
    if(document.activeElement!==menu){
      const signature=JSON.stringify(row.versions.map(v=>[v.id,v.created,v.mirrored,v.operation]));
      if(menu.dataset.options!==signature){
        menu.replaceChildren(new Option('画像の履歴',''));
        row.versions.forEach((v,index)=>menu.add(new Option(
          `版 ${index+1}${v.operation==='opposite_angle_flip'?'（反対側から反転）':v.mirrored?'（反転）':''} / ${v.created||''}`,v.id)));
        menu.dataset.options=signature;
      }
      if(menu.value!==row.selected)menu.value=row.selected;
    }
    const flip=card.querySelector('[data-flip-angle]');
    if(flip){
      const opposite=profile.views[OPPOSITE[a]];
      flip.disabled=state.busy||!opposite?.versions.some(v=>v.id===opposite.selected&&v.url);
    }
  });
}
async function selectHistoryVersion(angle,id){
  const pose=selected,row=state.reviews[pose]?.views[angle];if(!row||row.selected===id)return;
  const previous=structuredClone(row),priorApproval=state.approvals[pose],request={pose,angle,id,serial:++versionRequestSerial};
  const key=pose+'|'+angle;pendingVersions.set(key,request);row.selected=id;row.status='pending';delete row.approval_inheritance;delete state.approvals[pose];
  updateReviewCards();renderList();
  const ok=await act('select_version',{pose,angle,version:id});
  if(pendingVersions.get(key)!==request)return;
  pendingVersions.delete(key);
  if(!ok&&state.reviews[pose]){
    state.reviews[pose].views[angle]=request.confirmed||previous;
    const approval=request.confirmed?request.confirmedApproval:priorApproval;
    if(approval)state.approvals[pose]=approval;else delete state.approvals[pose];
  }else if(ok&&request.confirmed?.selected===id){
    state.reviews[pose].views[angle]=request.confirmed;
    if(request.confirmedApproval)state.approvals[pose]=request.confirmedApproval;
  }
  updateReviewCards();renderList();
}
function reloadPoseImages(){
  // Refresh only image requests: preserve unsaved feedback, weights and approval state.
  const stamp=String(Date.now())+'-'+Math.random().toString(36).slice(2);
  const images=[...$('reviewAngles').querySelectorAll('img')];
  document.querySelectorAll('[data-pose]').forEach(item=>{
    if(item.dataset.pose===selected)images.push(...item.querySelectorAll('img'));
  });
  for(const img of images){
    const source=img.getAttribute('src');if(!source)continue;
    const url=new URL(source,document.baseURI);url.searchParams.set('ff_reload',stamp);
    const frame=img.closest('.reviewPhoto,.referenceFrame');
    if(frame){frame.innerHTML=reviewPhotoContents(url.href,img.alt);frame.setAttribute('aria-busy','true');initReviewPhotos(frame);initPhotos();continue;}
    img.src=url.href;
    if(img.dataset.full)img.dataset.full=url.href;
  }
}
function initPhotos(){document.querySelectorAll('[data-full]').forEach(el=>el.onclick=()=>{
  $('fullPhoto').src=el.dataset.full;$('photoTitle').textContent=el.alt||'画像確認';
  if(!photoDialog.open)photoDialog.showModal();
});}
function currentProfile(){return state.reviews[selected]||{feedback:'',memo:'',views:Object.fromEntries(ANGLES.map((a,i)=>[a,{status:'pending',feedback:'',memo:'',weight:[100,25,25,50,50][i],priority:[100,25,25,50,50][i],strictness:[100,25,25,50,50][i],versions:[],selected:''}]))};}
function changeProfile(mutate){
  if(!profileDraft)profileDraft={pose:selected,value:structuredClone(currentProfile())};
  mutate(profileDraft.value);state.reviews[selected]=structuredClone(profileDraft.value);profileEdit();
}
let pendingPoseSelection=null;
function clearPoseSnapshot(data){
  data.shapeOptions=[];data.revisionSelection='';data.historyShapeCount=0;
  data.referenceImages=null;data.mouthClose=null;data.fixedMirrorAvailable={ready:false,source:null};
}
async function selectPose(pose){
  if(pose===selected)return;
  // Flush captures the old pose's draft synchronously; queued saves retain their order.
  flush();
  const request={pose};pendingPoseSelection=request;
  selected=pose;state.selected=pose;clearPoseSnapshot(state);lastDetail='';
  document.activeElement?.blur();renderDetail();renderList();
  try{await queueEdit({selected:pose});}
  finally{if(pendingPoseSelection===request)pendingPoseSelection=null;}
}
function syncSculptSymmetry(preset=false){
  const c=state.config,targets={};
  if(preset){
    const flags={};
    for(const left of state.poses.filter(p=>p.endsWith('Left'))){
      const right=left.slice(0,-4)+'Right';
      if(state.poses.includes(right)&&(c.sculptSymmetryPairs?.[left]??!!c.sculptSymmetry))flags[c.sculptSymmetryDirection==='RIGHT_TO_LEFT'?left:right]=true;
    }
    configEdit('sculptMirrorPoses',flags);
  }
  for(const left of state.poses.filter(p=>p.endsWith('Left'))){
    const right=left.slice(0,-4)+'Right';
    if(!state.poses.includes(right))continue;
    if(c.sculptMirrorPoses){if(c.sculptMirrorPoses[left])targets[left]=right;if(c.sculptMirrorPoses[right])targets[right]=left;}
    else if(c.sculptSymmetryPairs?.[left]??!!c.sculptSymmetry){const [from,to]=c.sculptSymmetryDirection==='RIGHT_TO_LEFT'?[right,left]:[left,right];targets[to]=from;}
  }
  state.sculptSymmetryTargets=targets;
  renderStatus();renderList();renderDetail();
}
function renderList(){
  const key=JSON.stringify([selected,$('filterPose').value,state.poses,state.sculptSymmetryTargets,Object.fromEntries(Object.entries(state.reviews).map(([p,v])=>[p,[ANGLES.filter(a=>v.views[a].status==='approved').length,v.views.front.selected]]))]);
  if(key===lastList)return;lastList=key;
  $('poseListTitle').textContent=`表情一覧（${state.poses.length}＋Neutral）`;
  $('poseList').innerHTML=['Neutral',...state.poses].filter(p=>p.toLowerCase().includes($('filterPose').value.toLowerCase())).map(p=>{
    const profile=state.reviews[p];const count=profile?ANGLES.filter(a=>profile.views[a].status==='approved').length:0;
    const row=profile?.views.front;const url=p==='Neutral'?state.neutralImages.front:row?.versions.find(v=>v.id===row.selected)?.url;
    const approved=p!=='Neutral'&&count===ANGLES.length;
    const mirrorSource=state.sculptSymmetryTargets?.[p];
    const check=p==='Neutral'?'<span class="poseCheckSpacer"></span>':`<input type="checkbox" data-check-pose="${esc(p)}" aria-label="${esc(p)} を一括造形の対象にする" ${checkedExpressions.has(p)?'checked':''}>`;
    return `<div class="poseCheckRow">${check}<button ${mirrorSource?'title="'+esc(mirrorSource)+'からミラー（非AI）"':''} class="poseItem ${selected===p?'active':''} ${approved?'fullyApproved':''} ${mirrorSource?'mirroredPose':''}" data-pose="${esc(p)}">${url?`<img src="${esc(url)}">`:'<span class="notready">未出力</span>'}<span class="poseApproval"><b>${esc(p)}</b><small>${p==='Neutral'?'Neutral撮影・確認':mirrorSource?'ミラー元：'+esc(mirrorSource):count+'/5 承認'}</small>${p==='Neutral'?'':`<div class="progress" role="progressbar" aria-label="${esc(p)}の画像承認状況" aria-valuemin="0" aria-valuemax="5" aria-valuenow="${count}"><div class="bar" style="width:${100*count/ANGLES.length}%"></div></div>`}</span></button></div>`;
  }).join('');
  $('poseList').querySelectorAll('button.poseItem[data-pose]').forEach(e=>e.onclick=()=>selectPose(e.dataset.pose).catch(notify));
}
function renderShapeOptions(){
  const options=state.shapeOptions||[],preferred=state.reviews?.[selected]?.revisionSource;
  const selectedKey=options.some(row=>row.key===preferred)?preferred:(state.revisionSelection||'');
  const menu=$('revisionSource'),signature=JSON.stringify([selected,options,selectedKey]);
  if(menu._shapeSignature===signature)return;
  menu._shapeSignature=signature;
  const shapeLabels={original:'本番',new:'生成',edit:'修正',rebuild:'作り直し',difference:'差分計算',mirror:'ミラー（非AI）'};
  const statusLabels={working:'処理中',ready:'完了',needs_review:'要確認',applied:'適応済み',original:'既存'};
  menu.innerHTML=options.length?options.map(row=>`<option value="${esc(row.key)}">${esc(row.key)} · ${shapeLabels[row.mode]||row.mode} / ${statusLabels[row.status]||row.status}${row.manual_review_required?'（目視後に適応可）':''}${row.target_mismatch?'（変形対象が作成時と不一致）':row.missing.length?'（一部メッシュなし）':''}</option>`).join(''):'<option value="">既存シェイプなし</option>';
  menu.value=selectedKey;
}
function renderDetail(){
  const profile=currentProfile();const key=JSON.stringify([selected,profile,state.neutralImages,state.busy,state.shapeOptions,state.revisionSelection,state.mouthClose]);
  if(key===lastDetail){updateReferencePhotos();return;}lastDetail=key;
  $('neutralSection').style.display=selected==='Neutral'?'':'none';
  $('reviewSection').style.display=selected==='Neutral'?'none':'';
  $('weightsSection').style.display=selected==='Neutral'?'none':'';
  $('neutralAngles').innerHTML=ANGLES.map((a,i)=>`<div class="angle"><b>${LABELS[i]}</b>${photo(state.neutralImages[a],a)}</div>`).join('');
  $('neutralState').textContent=Object.keys(state.neutralImages).length===5?'5方向読込済み（Neutralはユーザー確認）':'未撮影／不足';
  if(selected!=='Neutral'){
    $('selectedTitle').textContent=selected;
    $('poseState').textContent=state.approvals[selected]?'承認済み':'確認中';
    $('expressionFeedback').value=profile.feedback;$('modelMemo').value=profile.memo;
    $('revisionPrompt').value=profile.revisionPrompt||'';
    renderShapeOptions();
    if($('reviewAngles').dataset.pose!==selected)$('reviewAngles').innerHTML=ANGLES.map((a,i)=>{
      const row=profile.views[a], version=row.versions.find(v=>v.id===row.selected);
      const opposite=OPPOSITE[a], sourceRow=opposite?profile.views[opposite]:null;
      const sourceVersion=sourceRow?.versions.find(v=>v.id===sourceRow.selected);
      return `<div class="angle ${esc(row.status)}" data-review-angle="${a}"><div class="angleHead"><b>${LABELS[i]}</b><span data-review-status>${row.status==='approved'?(row.approval_inheritance?'✓ 連動承認':'✓ 承認'):row.status==='feedback'?'要修正':'未承認'}</span></div><div class="referenceThumb"><div class="referenceFrame" data-reference-angle="${a}"></div></div>${reviewPhoto(version?.url,a)}<select class="version" data-history-angle="${a}"><option value="">画像の履歴</option>${row.versions.map((v,n)=>`<option value="${esc(v.id)}" ${v.id===row.selected?'selected':''}>版 ${n+1}${v.operation==='opposite_angle_flip'?'（反対側から反転）':v.mirrored?'（反転）':''} / ${esc(v.created||'')}</option>`).join('')}</select><textarea data-feedback="${a}" placeholder="角度別Feedback">${esc(row.feedback)}</textarea><div class="twobuttons"><button data-regen="${a}" class="warn">個別再生成</button>${opposite?`<button data-flip-angle="${a}" title="同じ表情の${LABELS[ANGLES.indexOf(opposite)]}画像を左右反転して、このアングルの新しい版として採用します" ${state.busy||!sourceVersion?.url?'disabled':''}>反対側から反転</button>`:`<button data-approve="${a}" class="ok">承認</button>`}</div>${opposite?`<div class="twobuttons"><button data-approve="${a}" class="ok">承認</button></div>`:''}</div>`;
    }).join('');
    $('weightAngles').innerHTML=ANGLES.map((a,i)=>{
      const row=profile.views[a];return `<div class="angle"><b>${LABELS[i]}</b><div class="weightline"><span>ウエイト</span><input type="range" min="0" max="100" data-weight="${a}:weight" value="${row.priority}"><input type="number" min="0" max="100" data-weight="${a}:weight" value="${row.priority}"></div><textarea data-memo="${a}" placeholder="角度別造形メモ">${esc(row.memo)}</textarea></div>`;
    }).join('');
    $('reviewAngles').querySelectorAll('select[data-history-angle]').forEach(e=>{
      e.onchange=()=>e.value&&selectHistoryVersion(e.dataset.historyAngle,e.value);
      e.onblur=()=>updateReviewCards();
    });
    document.querySelectorAll('[data-feedback]').forEach(e=>{
      e.value=profile.views[e.dataset.feedback].feedback;
      e.oninput=()=>changeProfile(p=>p.views[e.dataset.feedback].feedback=e.value);
    });
    document.querySelectorAll('[data-memo]').forEach(e=>e.oninput=()=>changeProfile(p=>p.views[e.dataset.memo].memo=e.value));
    document.querySelectorAll('[data-weight]').forEach(e=>e.oninput=()=>{
      const[a,k]=e.dataset.weight.split(':');const value=Math.max(0,Math.min(100,Math.round(+e.value||0)));
      document.querySelectorAll('[data-weight]').forEach(other=>{if(other.dataset.weight===e.dataset.weight)other.value=value;});
      changeProfile(p=>Object.assign(p.views[a],{weight:value,priority:value,strictness:value}));
    });
    for(const [field, action] of [['regen','regenerate'],['flipAngle','flip_angle'],['approve','approve']]){
      const attribute=field==='flipAngle'?'flip-angle':field;
      document.querySelectorAll(`[data-${attribute}]`).forEach(button=>{
        const angle=button.dataset[field];
        button.onclick=()=>act(action,field==='flipAngle'?{angle}:{angles:[angle]});
        addButtonFeedback(button,`${action}:${selected}:${angle}`);
      });
    }
  }
  $('reviewAngles').dataset.pose=selected;
  updateReviewCards();
  initReviewPhotos();updateReferencePhotos();initPhotos();
  renderStatus();
}
function renderMeshes(){
  const key=JSON.stringify([state.meshes,state.config.captureTargets,state.config.meshTargets,state.config.capturePrimary,state.config.deformPrimary]);
  if(key===lastMeshes)return;lastMeshes=key;
  const groups=new Map();
  for(const mesh of state.meshes){
    if(!groups.has(mesh.group))groups.set(mesh.group,[]);
    groups.get(mesh.group).push(mesh);
  }
  for(const[id,cfg,count]of [['captureTargets','captureTargets','captureMeshCount'],['meshTargets','meshTargets','modelMeshCount']]){
    const chosen=state.config[cfg];
    $(id).innerHTML=[...groups].map(([group,items])=>`<details open><summary class="treeGroupTitle">▣ ${esc(group)}</summary><div class="treeGroup">${items.map(o=>`<label class="objectRow"><input type="checkbox" value="${esc(o.name)}" ${chosen.includes(o.name)?'checked':''}><span class="objname">◇ ${esc(o.name)}</span><span class="objtype">${esc(o.type)}</span></label>`).join('')}</div></details>`).join('')||'<div class="hint">シーンにメッシュがありません</div>';
    const missing=chosen.filter(n=>!state.meshes.some(o=>o.name===n&&o.type==='MESH'));
    if(missing.length)$(id).insertAdjacentHTML('beforeend',`<div style="color:#ff9191">不足: ${missing.map(esc).join(', ')}</div>`);
    $(id).querySelectorAll('input').forEach(e=>e.onchange=()=>configEdit(cfg,[...$(id).querySelectorAll('input:checked')].map(x=>x.value)));
    $(count).textContent=`${chosen.length-missing.length} / ${state.meshes.length} 件選択`;
  }
  for(const id of ['deformPrimary']){
    $(id).innerHTML='<option value="">指定してください</option>'+state.meshes.filter(o=>o.type==='MESH').map(o=>`<option value="${esc(o.name)}">${esc(o.name)}</option>`).join('');
    $(id).value=state.config[id]||'';
  }
}
function renderStatus(){
  const progress=pendingMirror&&state.generationProgress?.operation_id!==pendingMirror.operation_id?pendingMirror:state.generationProgress;
  const busy=state.busy||!!pendingMirror||historyClearPending, mirrorProgress=['mirror','flip_angle','mirror_shape'].includes(progress?.operation);
  const phaseLabels={queued:'待機列',running:'生成中',stopping:'停止処理中',stopped:'停止',stop_unconfirmed:'停止確認不能',completed:'完了',failed:'エラー',interrupted:'中断'};
  if(mirrorProgress)Object.assign(phaseLabels,{running:'反転処理中',completed:'反転完了',failed:'反転エラー'});
  const stageLabels={dot_waiting:'Dotへ送信中',dot_started:'Dotで生成中',dot_uncertain:'Dot送信未確認',dot_submitted:'Dotへ依頼済み',dot_login_required:'ログイン待ち',dot_awaiting_setup:'Dot設定待ち',dot_destination_required:'Dotの選択待ち',dot_conversation_required:'Dotの会話準備中',dot_not_sent:'Dot未送信・再開待ち',dot_quota_exhausted:'Dot利用上限で中断',dot_failed:'Dotの実行中断',dot_unreported:'進捗更新なし・Dot実行状態不明',dot_stopping:'Dotの停止確認待ち',connecting:'接続中',authenticated:'認証済み',requesting_generation:'生成依頼中',generating:'画像生成中',image_saved:'保存済み',ready_to_display:'保存完了',mirroring:'左右反転・保存中'};
  $('generationBar').max=Math.max(1,progress?.total||0);
  $('generationBar').value=progress?.completed||0;
  $('generationSpinner').hidden=!busy;
  $('pickWorkFolder').disabled=state.busy||state.folderPicking;
  $('workFolderHint').textContent=workFolderDraft!==null?'作業フォルダ未反映：'+workFolderDraft+' ／ フォーカスを外すかEnterで読み込み':state.folderPicking?'フォルダ選択中…':state.projectStatus?.status==='missing'?'作業フォルダ未選択':'保存先：'+state.config.outputRoot;
  if(workFolderDraft===null&&state.projectStatus)$('workFolderHint').textContent+=' ／ '+state.projectStatus.message;
  const characters=$('characterName');
  const options='<option value="">＋新規キャラ</option>'+(state.characters||[]).map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('');
  if(characters._options!==options){characters.innerHTML=options;characters._options=options;}
  if($('newCharacter').style.display==='none')characters.value=state.config.characterName||'';
  characters.disabled=$('createCharacter').disabled=busy||!state.characters?.length;
  $('duplicateCharacter').disabled=characters.disabled;
  $('characterSceneCheck').style.display=state.characterSceneConfirmed===false&&state.characters?.length?'':'none';
  $('characterSceneHint').textContent=`対象を確認してください · ${state.blendFile||'未保存の .blend'} / ${state.scene}`;
  $('confirmCharacterScene').disabled=busy;
  const ue=state.ueCapture, ueButton=$('captureUE');
  ueButton.disabled=busy||!state.config.workFolder||state.projectStatus?.status==='missing';
  ueButton.textContent=ue?.status==='running'?`UE撮影中 ${ue.completed}/${ue.total}`:
    ue?.status==='connecting'?'UEへ接続中…':ue?.status==='awaiting_selection'?'MetaHuman選択待ち':
    ue?.status==='validating'?'撮影結果を確認中…':'新しく生成（UE）';
  if(ue?.status==='failed'&&reportedUEError!==ue.id){
    reportedUEError=ue.id;
    window.alert(ue.error);
  }
  $('datasetWarning').hidden=!state.datasetWarning;
  if($('datasetWarning').textContent!==(state.datasetWarning||''))$('datasetWarning').textContent=state.datasetWarning||'';
  $('restoreDatasetIndex').hidden=!state.canRestoreDatasetIndex;
  $('restoreDatasetIndex').disabled=busy;
  $('codexPath').value=state.codexPath||'';
  $('generationLabel').textContent=progress?`${phaseLabels[progress.status]||progress.status} · 保存 ${progress.completed}/${progress.total}枚${!mirrorProgress&&progress.requests!=null?' · AI '+(progress.requests_completed||0)+'/'+progress.requests+'回':''}${progress.current?' · '+progress.current.pose+' / '+(progress.current.angle==='tile'?'5方向タイル':LABELS[ANGLES.indexOf(progress.current.angle)]):''}${progress.status==='running'?' · '+(stageLabels[progress.stage]||progress.stage||'処理中'):''}${progress.failed?' · 失敗 '+progress.failed+'枚':''}${progress.cancelled?' · 未完了 '+progress.cancelled+'枚':''}`:'画像生成：待機';
  if(progress?.mirrored_completed)$('generationLabel').textContent+=' · 反転作成 '+progress.mirrored_completed+'枚';
  const total=state.poses.length*5;const count=Object.values(state.reviews).reduce((n,p)=>n+ANGLES.filter(a=>p.views[a].status==='approved').length,0);
  $('countLabel').textContent=`${count} / ${total} 承認`;$('progressBar').style.width=(total?100*count/total:0)+'%';
  $('approvalProgress').setAttribute('aria-valuemax',total);$('approvalProgress').setAttribute('aria-valuenow',count);
  $('connectionBadge').textContent=transportOK?'● '+(state.connection?.loopcut?'Loopcut':'Blender')+'接続 / '+state.scene:'● 未接続';$('connectionBadge').classList.toggle('off',!transportOK);
  $('captureLook').textContent=state.captureLook;
  renderLog();
  const usage=state.usage||{};
  $('usagePanel').innerHTML=(usage.windows||[]).map(w=>`<label>${esc(w.label)} / ${w.minutes<1440?w.minutes/60+'時間':w.minutes/1440+'日'}枠：残り${Number(w.remaining_percent).toFixed(0)}%</label><div class="progress"><div class="bar" style="width:${Number(w.remaining_percent)}%"></div></div><label>回復予定：${w.resets_at?esc(new Date(w.resets_at*1000).toLocaleString()):'不明'}</label>`).join('')+`<label>${esc(state.usageStatus||'利用枠未取得')}</label><label>取得：${usage.fetched_at?esc(new Date(usage.fetched_at*1000).toLocaleTimeString()):'未取得'}</label><label>待ち画像：${state.queued}</label><label>処理：${state.busy?'実行中':'待機'}</label><span class="hint">タブを閉じてもLoopcutが動作中なら処理は継続します。</span>`;
  if($('handoffPrompt').value!==(state.handoffPrompt||''))$('handoffPrompt').value=state.handoffPrompt||'';
  $('handoffTargetLabel').textContent=state.handoffPrompt?(state.handoffTarget==='codex'?'CODEX / BlenderMCP向け':'Loopcut向け')+'（出力済み）':'';
  const block=['resetModelingInstructions','revisionPrompt','revisionSource','reviseShape','rebuildShape','applyRevision','clearShapeHistory','runPoseModel','makePosePrompt','executionMode','makePrompt','generationNote','modelMode','batchNumbers','missingOnly','runSelectedBatches','runAllBatches','batchSelect','generatePose','generatePoseAll','simulateBatch','tileGeneration','symmetryMode','regenAll','approveAll','mirrorPose','runModel','neutralPreview','neutralCaptureDetail','loadNeutral','loadDataset','autoCodex','runRigEyes','promptRigEyes','runRigJaw','promptRigJaw'];
  block.forEach(id=>$(id).disabled=busy);
  if(state.frontPreviewOpen){
    $('neutralPreview').disabled=$('neutralCaptureDetail').disabled=true;
  }
  $('neutralCaptureDetail').title=state.frontPreviewOpen?'Blenderで構図を確定するか、正面プレビューを閉じてください':'';
  for(const id of ['reloadMeshes','reloadCaptureMeshes']){
    $(id).disabled=busy||meshReloadPending;
  }
  $('manualModel').disabled=$('manualEffort').disabled=busy||state.config.modelMode==='AUTO';
  $('imageModelMode').disabled=busy;
  const dotImageMode=state.config.imageModelMode==='DOT';
  $('imageManualModel').disabled=$('imageManualEffort').disabled=busy||state.config.imageModelMode!=='MANUAL';
  const imageModelError=dotImageMode?'':state.modelSelectionErrors?.REFERENCE_IMAGE;
  if(imageModelError){
    for(const id of ['simulateBatch','runSelectedBatches','runAllBatches'])$(id).disabled=true;
    if(!progress)$('generationLabel').textContent=imageModelError;
  }
  const currentPose=state.selected, counterpart=currentPose.endsWith('Left')?currentPose.slice(0,-4)+'Right':currentPose.endsWith('Right')?currentPose.slice(0,-5)+'Left':'';
  $('copyOppositeSettings').disabled=busy||!state.poses.includes(counterpart);
  $('copyOppositeSettings').title=counterpart&&state.poses.includes(counterpart)?counterpart+'から優先度・厳密さ・造形メモをコピー（左右アングルを交換）':'左右に対のある表情で使用できます';
  const pairLeft=selected.endsWith('Left')?selected:selected.endsWith('Right')?selected.slice(0,-5)+'Left':'';
  const pairRight=pairLeft?pairLeft.slice(0,-4)+'Right':'';
  const hasPair=!!pairLeft&&state.poses.includes(pairLeft)&&state.poses.includes(pairRight);
  $('sculptSymmetry').checked=!!state.config.sculptSymmetry;
  $('sculptLeftToRight').checked=state.config.sculptSymmetryDirection!=='RIGHT_TO_LEFT';
  $('sculptRightToLeft').checked=state.config.sculptSymmetryDirection==='RIGHT_TO_LEFT';
  $('useBlenderSkill').checked=state.config.useBlenderSkill!==false;$('useBlenderSkill').disabled=busy;
  $('previewExpression').checked=!!state.config.previewExpression;$('previewExpression').disabled=busy;
  for(const id of ['sculptSymmetry','sculptLeftToRight','sculptRightToLeft','poseSculptSymmetry'])$(id).disabled=busy;
  $('poseSculptSymmetryLabel').hidden=!hasPair;
  const mirrorSource=state.sculptSymmetryTargets?.[selected],mirrored=!!mirrorSource;
  $('poseSculptSymmetry').checked=hasPair&&mirrored;
  $('poseSculptSymmetryHint').textContent=mirrored?mirrorSource+' → '+selected+'（非AI・この表情のみ）':'';
  const nativeAvailable=!!state.connection?.loopcut;
  const nativeOption=$('executionMode').querySelector('option[value="loopcut"]');
  nativeOption.disabled=!nativeAvailable;
  nativeOption.title=nativeAvailable?'':'通常のBlenderでは利用できません';
  const mode=state.config.executionMode;
  const routeLabel=mode==='codex'?'CODEXからBlenderMCP経路':'Loopcut標準Astra経路';
  $('poseExecutionRoute').textContent='実行先：'+routeLabel;
  const startReason=busy?'別の処理を実行中です':mode==='loopcut'&&!nativeAvailable?'通常のBlenderではLoopcut経路を利用できません。':mode==='codex'&&!state.connection?.codex?'Codex実行ファイルを指定してください。':state.modelSelectionErrors?.MODEL_EDIT||'';
  $('runModel').disabled=!!startReason;
  $('runModel').title=startReason||'承認画像・重み・対象を点検して'+routeLabel+'で造形';
  updateCheckedActions();
  $('modelStartHint').textContent=startReason;
  for(const [id,kind] of [['Eyes','eyes'],['Jaw','jaw']]){
    const available=state.rigAvailability?.[kind],rig=state.rigResult?.kind===kind?state.rigResult:null;
    $('runRig'+id).disabled=!!startReason||!available?.ready;
    $('promptRig'+id).disabled=busy||!available?.ready;
    const working=state.rigBusy&&state.rigKind===kind;
    $('rigSpinner'+id).hidden=!working;
    const backup=rig?.retention?.status==='cleaned'?' ／ バックアップ整理済み':rig?.backup_file?' ／ バックアップ：'+rig.backup_file:'';
    $('rigHint'+id).textContent=(working?'検査・スキニング処理中…':rig?('結果：'+rig.status+backup):(available?.message||'参照画像・変形対象を確認してください'))+' ／ '+routeLabel;
  }

  const derived=selected==='mouthClose',mouth=state.mouthClose;
  $('mouthCloseDependencies').hidden=!derived;
  $('weightAngles').style.display=derived?'none':'';
  $('modelMemo').disabled=busy||derived||mirrored;
  $('revisionPrompt').disabled=busy||derived;
  if(derived){
    $('mouthCloseSources').textContent=(mouth?.sources||[]).map(row=>row.pose+'：'+(row.ready?'本番キー準備済み':row.issues.join(' / '))).join(' ／ ');
    $('mouthCloseState').textContent=mouth?.message||'計算元を確認中';
    $('mouthCloseState').style.color=mouth?.stale?'#ffc56b':mouth?.ready?'#8ee4ac':'#ffc56b';
  }
  $('runPoseModel').textContent=derived?'差分からmouthCloseを作成':'Blenderで造形開始';
  $('poseExecutionRoute').textContent=derived?'実行先：Facial Forge内の差分計算（AI送信なし）':'実行先：'+routeLabel;
  const poseReason=derived?(busy?'別の処理を実行中です':!mouth?.ready?(mouth?.message||'計算元が不足しています'):''):startReason||(selected==='Neutral'?'造形する表情を選択してください':'');
  $('runPoseModel').disabled=!!poseReason||mirrored;
  $('mirrorShape').hidden=false;
  $('mirrorShape').disabled=busy||!state.fixedMirrorAvailable?.ready;
  $('mirrorShape').title=state.fixedMirrorAvailable?.ready?state.fixedMirrorAvailable.source+'から固定Pythonで転写（生成AI不使用）':'反対側の完了済みシェイプを変形対象に用意してください';
  $('runPoseModel').title=poseReason||(derived?'本番の2シェイプから差分候補を作成':selected+'のShape Keyを'+routeLabel+'で制作');
  $('poseModelHint').textContent=mirrored?'反対側の表情から造形してください。修正・適応は下で操作できます。':poseReason;
  const preferred=state.reviews[selected]?.revisionSource||state.revisionSelection;
  const sourceShape=(state.shapeOptions||[]).find(row=>row.key===preferred)||(state.shapeOptions||[]).find(row=>row.key===state.revisionSelection);
  const hasSource=sourceShape?.objects.includes(state.config.deformPrimary);
  $('reviseShape').disabled=$('rebuildShape').disabled=derived||!!poseReason||!hasSource;
  $('applyRevision').disabled=busy||!sourceShape?.can_apply;
  $('applyRevision').title=sourceShape?.manual_review_reason||(sourceShape?.manual_review_required?'転写の未対応・低信頼箇所をプレビューで確認してから適応してください（適応前にバックアップします）':'');
  $('clearShapeHistory').disabled=busy||selected==='Neutral'||!(state.historyShapeCount>0)||(!nativeAvailable&&!state.connection?.codex);
  $('clearShapeHistory').title=(nativeAvailable?'Loopcut':'BlenderMCP')+'経由で履歴キーを削除します。本番キー・Basis・別表情は残します。';
  $('reloadShapeKeys').disabled=busy||selected==='Neutral'||(!nativeAvailable&&!state.connection?.codex);
  $('reloadShapeKeys').title=(nativeAvailable?'Loopcut':'BlenderMCP')+'経由で現在のシェイプ一覧を再取得します';
  const historyClearing=historyClearPending||state.historyClear?.status==='running';
  const shapeReloading=historyClearPending==='reload'||state.shapeReload?.status==='running';
  $('historyClearSpinner').hidden=!(historyClearing||shapeReloading);
  $('historyClearStatus').textContent=shapeReloading?'シェイプ一覧を再取得中…':historyClearing?'修正履歴を削除中…':state.shapeReload?.pose===selected&&state.shapeReload.status==='failed'?'再取得失敗：'+state.shapeReload.error:state.historyClear?.pose===selected?(state.historyClear.status==='failed'?'履歴クリア失敗：'+state.historyClear.error:state.historyClear.route+'経由で '+state.historyClear.removed_count+'件を削除'):'';
  $('revisionHint').textContent=derived?'mouthCloseはAI修正しません。計算元の2シェイプを修正・本番適応してから再計算してください。差分候補の適応時に旧mouthClose履歴を削除します。':!sourceShape?'既存のシェイプを作成・選択してから修正してください。':sourceShape.target_mismatch?'変形対象が作成時と異なります。適応するには元の変形対象に戻してください。':sourceShape.manual_review_required?'ミラー候補には未対応・低信頼箇所があります。選択中のシェイプをプレビューで確認し、必要なら修正してから適応してください。':'修正・作り直しは別キーを作成します。表情プレビューは選択中のシェイプを表示します。適応すると、この表情の旧キーを削除します。';
  $('makePosePrompt').disabled=busy||selected==='Neutral'||derived||mirrored;
  $('makePrompt').disabled=busy||selected==='Neutral'||derived||mirrored;
  $('copyOppositeSettings').disabled=busy||mirrored||!hasPair;
  document.querySelectorAll('#reviewSection button,#reviewSection input,#reviewSection select,#reviewSection textarea,#weightAngles input,#weightAngles textarea').forEach(e=>e.disabled=busy||mirrored);
  for(const id of ['generatePose','generatePoseAll','regenAll'])$(id).disabled=busy||mirrored||!!imageModelError;
  document.querySelectorAll('[data-regen]').forEach(button=>{button.disabled=busy||mirrored||!!imageModelError;});
  const stoppable=state.imageStop;
  const stopBatch=$('stopImageBatch'),stopPose=$('stopImagePose');
  if(stopBatch)stopBatch.disabled=!stoppable?.batch;
  if(stopPose)stopPose.disabled=!stoppable?.poses.includes(selected);
  if(!busy&&!mirrored)document.querySelectorAll('[data-flip-angle]').forEach(e=>{
    const row=state.reviews[selected]?.views[OPPOSITE[e.dataset.flipAngle]];
    e.disabled=!row?.versions.find(v=>v.id===row.selected)?.url;
  });
  renderSculptStatus(state);
  const recovery=state.creditRecovery;
  const displayedRecovery=(!state.currentInterruptedJob||state.currentInterruptedJob===recovery?.job)?recovery:null;
  const recoveryEnabled=creditRecoveryPending??!!state.config.autoResumeAfterCredits;
  $('autoCreditResume').checked=recoveryEnabled;
  $('autoCreditResume').disabled=creditRecoveryPending!==null;
  $('autoCreditStatus').textContent=recoveryEnabled?(displayedRecovery?.message||'利用枠による停止時に自動再開します')+(displayedRecovery?.reset_at?' · 回復予定 '+new Date(displayedRecovery.reset_at*1000).toLocaleString():''):'';
  const waitingCredits=recoveryEnabled&&['checking','waiting'].includes(recovery?.status);
  const batchCanContinue=['stopped','interrupted'].includes(state.sculptBatch?.status)&&!state.sculptBatch.current;
  const routeUnavailable=mode==='loopcut'?!nativeAvailable:!state.connection?.codex;
  $('stopJob').disabled=(!state.busy&&!waitingCredits)||historyClearing||!!pendingMirror||
    (mirrorProgress&&progress.status==='running')||['connecting','running','validating'].includes(ue?.status);
  $('resume').disabled=busy||routeUnavailable||!state.currentInterruptedJob;
  $('resumeSculptBatch').hidden=!batchCanContinue;
  $('resumeSculptBatch').disabled=busy||routeUnavailable;
  renderPromptControls();
  if(state.characterSceneConfirmed===false){
    for(const id of ['neutralPreview','neutralCaptureDetail','runModel','runCheckedModel','runPoseModel',
      'runRigEyes','runRigJaw','reviseShape','rebuildShape','mirrorShape','applyRevision','clearShapeHistory',
      'resume','resumeSculptBatch'])$(id).disabled=true;
  }
}
function renderSculptStatus(snapshot){
  const batch=snapshot?.sculptBatch;
  const outcomes=Object.entries(batch?.outcomes||{});
  const processed=(batch?.completed||0)+outcomes.length;
  const runningBatch=['running','stopping'].includes(batch?.status);
  const job=snapshot?.activeSculpt;
  const bar=$('sculptBatchBar');
  bar.hidden=!runningBatch;
  bar.max=runningBatch?Math.max(1,batch.total):1;
  bar.value=runningBatch?processed:0;
  const stage=job?.qualityRound?`品質チェック中（${job.qualityRound}/${job.qualityTotal}）`:'造形中';
  let label='待機中';
  if(runningBatch){
    const scope=batch.checked?'チェックした表情':'全表情';
    const pose=job?.pose||batch.current;
    label=`${scope}：${batch.status==='stopping'?'停止中':stage} ${processed}/${batch.total}${pose?' · '+pose:''}`;
  }else if(job){
    label=`${job.pose} / ${stage}`;
  }else if(snapshot?.rigBusy){
    label=`${snapshot.rigKind==='eyes'?'目':'顎'}のジョイント処理中`;
  }
  const status=$('sculptBatchLabel');
  if(status.textContent!==label)status.textContent=label;
  $('sculptBatchSpinner').hidden=!(runningBatch||job||snapshot?.rigBusy);
  $('sculptBatchResults').hidden=!batch?.outcomes;
  if(batch?.outcomes){
    const review=outcomes.filter(([,row])=>row.status==='needs_review').length;
    const phase={completed:'処理終了',interrupted:'中断',stopped:'停止',superseded:'終了'}[batch.status];
    $('sculptBatchCounts').textContent=`${phase?phase+' · ':''}完了 ${batch.completed} / 要確認 ${review} / 保留 ${outcomes.length-review}${batch.error?' · '+batch.error:''}`;
    $('sculptBatchExceptions').hidden=!outcomes.length;
    const list=$('sculptBatchOutcomeList');
    const markup=outcomes.map(([pose,row])=>
      `<li>${esc(pose)} · ${row.status==='needs_review'?'要確認':'保留'} · ${esc(row.reason)}</li>`).join('');
    if(list.innerHTML!==markup)list.innerHTML=markup;
  }
}
function renderModelChoices(){
  const source=state.modelCatalogSource;
  if(state.config.imageModelMode==='DOT'){
    $('imageModelMode').value='DOT';
    for(const [id,label] of [['imageManualModel','-'],['imageManualEffort','-']]){
      const menu=$(id);
      const html=`<option>${label}</option>`;
      if(menu._modelOptions!==html){menu.innerHTML=html;menu._modelOptions=html;}
      menu.title='';
    }
  }else{
    renderModelChoice('REFERENCE_IMAGE',source,'imageModelMode','imageManualModel','imageManualEffort');
  }
  renderModelChoice('MODEL_EDIT',source,'modelMode','manualModel','manualEffort');
}
function renderModelChoice(stage,route,modeKey,modelKey,effortKey){
  const config=state.config;
  const rows=state.modelCatalogs?.[route]||[];
  const automatic=config[modeKey]!=='MANUAL';
  const auto=state.automaticModels?.[stage];
  const menu=$(modelKey);
  const selectedModel=(automatic?auto?.[0]:config[modelKey])||'';
  const loading=state.modelCatalogStatus?.[route]==='loading';
  const issue=loading?'モデル一覧を取得中…':state.modelSelectionErrors?.[stage];
  const placeholder=loading?'モデル一覧を取得中…':rows.length?'利用可能な設定を選択':'モデル一覧を取得できません';
  const options=rows.map(row=>`<option value="${esc(row.model)}">${esc(row.displayName)}</option>`);
  const entry=rows.find(row=>row.model===selectedModel);
  if(!entry){
    options.unshift(`<option value="${esc(selectedModel)}" disabled>${esc(selectedModel?selectedModel+'（'+placeholder+'）':placeholder)}</option>`);
  }
  menu.title=issue||'';
  const html=options.join('');
  if(menu._modelOptions!==html){menu.innerHTML=html;menu._modelOptions=html;}
  if(menu.value!==selectedModel)menu.value=selectedModel;
  const levels=entry?.efforts.length?entry.efforts:['low','medium','high','xhigh','max','ultra','minimal','none'];
  const effort=$(effortKey);
  const labels={low:'低',medium:'中',high:'高',xhigh:'最高',max:'Max',ultra:'Ultra',minimal:'最小',none:'なし'};
  const effortHTML=levels.map(level=>`<option value="${esc(level)}">${labels[level]}</option>`).join('');
  if(effort._modelOptions!==effortHTML){effort.innerHTML=effortHTML;effort._modelOptions=effortHTML;}
  effort.value=(automatic?auto?.[1]:config[effortKey])||'';
  const mode=$(modeKey);
  mode.value=config[modeKey]||'AUTO';
  mode.options[0].textContent='自動';
}
function initializeGenerationFold(snapshot){
  if(!snapshot.poses)return;
  const project=JSON.stringify([snapshot.config.workFolder,snapshot.config.outputRoot]);
  if(project===generationFoldProject)return;
  generationFoldProject=project;
  const complete=snapshot.poses.length>0&&snapshot.poses.every(pose=>ANGLES.every(angle=>{
    const row=snapshot.reviews[pose]?.views[angle];
    return row?.versions.some(version=>version.id===row.selected&&version.url&&!version.stale);
  }));
  $('generationControlsFold').open=!complete;
}
function applySnapshot(next){
  initializeGenerationFold(next);
  const switched=state&&(next.characterScope!==state.characterScope||next.config.workFolder!==state.config.workFolder||next.config.outputRoot!==state.config.outputRoot);
  if(switched){
    workFolderDraft=null;pendingVersions.clear();checkedExpressions.clear();lastList='';lastDetail='';
    delete $('reviewAngles').dataset.pose;
    clearTimeout(editTimer);draft={};profileDraft=null;pendingPoseSelection=null;
    $('newCharacter').style.display='none';
  }
  for(const pending of pendingVersions.values()){
    const row=next.reviews[pending.pose]?.views[pending.angle];
    if(row){pending.confirmed=structuredClone(row);pending.confirmedApproval=next.approvals[pending.pose];}
  }
  if(state&&!switched&&(editsInFlight||Object.keys(draft).length||profileDraft)){
    next.config={...next.config,...state.config,...draft};
    next.reviews={...next.reviews,...state.reviews};
  }
  for(const pending of pendingVersions.values()){
    const row=next.reviews[pending.pose]?.views[pending.angle];
    if(row&&row.versions.some(v=>v.id===pending.id)){row.selected=pending.id;row.status='pending';delete row.approval_inheritance;delete next.approvals[pending.pose];}
  }
  // An older poll must not switch the visible pose back or attach its shape menu
  // and MetaHuman thumbnails to the newly selected expression.
  if(pendingPoseSelection&&next.selected!==pendingPoseSelection.pose){
    next.selected=pendingPoseSelection.pose;clearPoseSnapshot(next);
  }
  state=next;
  renderVersion(state.version);
  if(state.config)renderModelChoices();
  if(!state.poses)return;
  const focus=document.activeElement;const editing=focus&&['INPUT','TEXTAREA','SELECT'].includes(focus.tagName);
  selected=state.selected;
  renderShapeOptions();renderStatus();renderList();updateReviewCards();renderMeshes();
  if(editing||Object.keys(draft).length||profileDraft){updateReferencePhotos();return;}
  for(const key of ['workFolder','datasetPath','neutralPath','generationNote','overallMemo','captureForward','executionMode'])$(key).value=key==='workFolder'?(workFolderDraft??(state.projectStatus?.status==='missing'?'':state.config.workFolder||'')):state.config[key]??'';
  $('symmetryMode').checked=!!state.config.symmetry;
  $('tileGeneration').checked=state.config.tileGeneration!==false;
  $('neutralResolution').value=state.config.neutralResolution;
  document.querySelectorAll('#settingsFold input,#neutralSection input,#neutralSection select,#modelFold #overallMemo').forEach(e=>e.disabled=state.busy);
  const batches=Math.ceil(state.poses.length/5);
  $('batchScopeHint').textContent=`1～${batches}を指定。重複番号は1回のみ実行。旧版を保持`;
  if(lastTop!==String(batches)){$('batchSelect').innerHTML=Array.from({length:batches},(_,i)=>`<option value="${i}"> ${i+1} (${i*5+1}–${Math.min(state.poses.length,(i+1)*5)})</option>`).join('');lastTop=String(batches);}
  renderList();renderDetail();
}
async function poll(){
  if(inFlight)return;inFlight=true;
  let receivedSnapshot=false;
  try{
    const response=await fetch('api/state',{signal:AbortSignal.timeout?.(15000)});
    if(!response.ok)throw Error('状態取得に失敗しました（HTTP '+response.status+'）');
    const next=await response.json();
    receivedSnapshot=true;
    transportOK=true;
    for(const result of next.commands||[]){
      const entry=waiting.get(result.id);
      if(!entry)continue;
      // Opening the native picker is acknowledged before the selection is applied.
      if(entry.action==='pick_work_folder'&&result.ok&&next.folderPicking)continue;
      clearTimeout(entry.timer);waiting.delete(result.id);
      if(result.ok)entry.resolve(result);
      else entry.reject(Object.assign(new Error(result.error),{logged:true}));
    }
    applySnapshot(next);
    syncWorkspaceRecovery(next);
    syncInterruptedJobs(next);
    syncUeMetahumanDialog(next.ueCapture);
    if(!usageRequested){usageRequested=true;rawCommand({action:'ui_ready'}).catch(notify);}
  }catch(e){
    if(receivedSnapshot){
      lastDetail='';
      const badge=$('connectionBadge');
      badge.textContent='● 接続済み — 画面更新エラー';
      badge.classList.remove('off');
      notify('画面更新エラー — '+e.message);
      return;
    }
    for(const [id,entry] of waiting){
      if(!entry.switching&&!(workspaceLoading.open&&entry.action==='edit'))continue;
      clearTimeout(entry.timer);waiting.delete(id);
      entry.reject(Error('切り替え結果を取得できませんでした。再接続後に作業フォルダとキャラクターを確認してください。'));
    }
    transportOK=false;renderSculptStatus(null);$('connectionBadge').textContent='● Blender未接続 — アドオンから開き直してください';$('connectionBadge').classList.add('off');
  }
  finally{inFlight=false;}
}
let recoveryRequired=false;
function syncWorkspaceRecovery(snapshot){
  const project=snapshot.projectStatus;
  const dialog=$('workspaceRecovery');
  const required=project?.status==='missing';
  workspaceRecoveryButton.hidden=!required;
  if(required){
    $('workspaceRecoveryPath').textContent=project.path||'';
    $('workspaceRecoveryReason').textContent=project.message;
    $('recoverPickFolder').disabled=$('recoverDefaultFolder').disabled=!!snapshot.folderPicking;
    if(!recoveryRequired){
      $('settingsFold').open=true;
      dialog.showModal();
    }
  }else if(dialog.open){
    dialog.close();
  }
  recoveryRequired=required;
}
workspaceRecoveryButton.onclick=()=>$('workspaceRecovery').showModal();
$('recoverPickFolder').onclick=()=>{ $('workspaceRecoveryError').textContent=''; return act('pick_work_folder'); };
$('recoverDefaultFolder').onclick=()=>{ $('workspaceRecoveryError').textContent=''; return act('open_default_workspace'); };
for(const key of ['datasetPath','neutralPath','generationNote','overallMemo','deformPrimary','captureForward','executionMode'])$(key).addEventListener('change',()=>configEdit(key,$(key).value));
$('characterName').onchange=async()=>{
  const name=$('characterName').value;
  $('newCharacter').style.display=name?'none':'';
  if(!name){$('newCharacterName').focus();return;}
  if(!await act('select_character',{name}))$('characterName').value=state.config.characterName;
};
$('createCharacter').onclick=async()=>{
  if(await act('create_character',{name:$('newCharacterName').value})){
    $('newCharacter').style.display='none';
    $('newCharacterName').value='';
    $('characterName').value=state.config.characterName;
  }
};
$('confirmCharacterScene').onclick=()=>act('confirm_character_scene',{blend_file:state.blendFile,scene:state.scene});
$('duplicateCharacter').onclick=async()=>{
  const name=window.prompt('複製先のキャラクター名',state.config.characterName);
  if(name===null)return;
  await act('duplicate_character',{name});
};
for(const [mode,model,effort,preferred] of [
  ['imageModelMode','imageManualModel','imageManualEffort','medium'],
  ['modelMode','manualModel','manualEffort','high'],
]){
  const saveEffort=()=>configEdit(effort,$(effort).value);
  const ensureEffort=()=>{
    const menu=$(effort);
    if(!menu.value&&menu.options.length){
      menu.value=[...menu.options].some(option=>option.value===preferred)?preferred:menu.options[0].value;
      saveEffort();
    }
  };
  $(mode).onchange=()=>{
    configEdit(mode,$(mode).value);
    renderModelChoices();
    if($(mode).value==='MANUAL')ensureEffort();
    renderStatus();
  };
  $(model).onchange=()=>{
    configEdit(model,$(model).value);renderModelChoices();ensureEffort();renderStatus();
  };
  $(effort).onchange=saveEffort;
}
$('executionMode').addEventListener('change',()=>{renderModelChoices();renderStatus();});
$('useBlenderSkill').onchange=()=>configEdit('useBlenderSkill',$('useBlenderSkill').checked);
$('previewExpression').onchange=()=>configEdit('previewExpression',$('previewExpression').checked);
$('generationNote').oninput=()=>configEdit('generationNote',$('generationNote').value);
$('sculptSymmetry').onchange=()=>{configEdit('sculptSymmetry',$('sculptSymmetry').checked);configEdit('sculptSymmetryPairs',{});syncSculptSymmetry(true);};
for(const id of ['sculptLeftToRight','sculptRightToLeft'])$(id).onchange=()=>{configEdit('sculptSymmetryDirection',$(id).value);syncSculptSymmetry(true);};
$('poseSculptSymmetry').onchange=()=>{const flags=state.config.sculptMirrorPoses||Object.fromEntries(Object.keys(state.sculptSymmetryTargets||{}).map(p=>[p,true]));configEdit('sculptMirrorPoses',{...flags,[selected]:$('poseSculptSymmetry').checked});syncSculptSymmetry();};
$('symmetryMode').onchange=()=>configEdit('symmetry',$('symmetryMode').checked);
$('tileGeneration').onchange=()=>configEdit('tileGeneration',$('tileGeneration').checked);
$('neutralResolution').onchange=()=>configEdit('neutralResolution',+$('neutralResolution').value);
$('expressionFeedback').oninput=()=>changeProfile(p=>p.feedback=$('expressionFeedback').value);
$('modelMemo').oninput=()=>changeProfile(p=>p.memo=$('modelMemo').value);
$('revisionPrompt').oninput=()=>changeProfile(p=>p.revisionPrompt=$('revisionPrompt').value);
$('revisionSource').onchange=async()=>{changeProfile(p=>p.revisionSource=$('revisionSource').value);renderStatus();try{await flush();}catch(e){notify(e);}};
$('filterPose').oninput=renderList;
$('reloadPoseImages').onclick=reloadPoseImages;
$('batchSelect').onchange=()=>{batch=+$('batchSelect').value;selectPose(state.poses[batch*5]);};
async function stopImages(scope){
  const run=state?.imageStop?.run;
  if(!run)return;
  try{await rawCommand({action:'stop_images',run,scope,pose:selected,character_scope:state.characterScope});}
  catch(error){notify(error);}
}
if($('stopImageBatch'))$('stopImageBatch').onclick=()=>stopImages('batch');
if($('stopImagePose'))$('stopImagePose').onclick=()=>stopImages('pose');
function batchAction(){return $('missingOnly').checked?'generate':'generate_all';}
$('simulateBatch').onclick=()=>act(batchAction(),{batch_ids:String(+$('batchSelect').value+1)});
$('runSelectedBatches').onclick=()=>act(batchAction(),{batch_ids:$('batchNumbers').value});
$('runAllBatches').onclick=()=>act(batchAction(),{all_batches:true});
$('generatePose').onclick=()=>act('generate');$('regenAll').onclick=()=>act('regenerate');$('approveAll').onclick=()=>act('approve');
$('generatePoseAll').onclick=()=>act('generate_all');
async function reloadMeshes(){
  if(!state||meshReloadPending)return;
  meshReloadPending=true;renderStatus();
  try{await act('reload_meshes');}
  finally{meshReloadPending=false;renderStatus();}
}
for(const id of ['reloadMeshes','reloadCaptureMeshes'])$(id).onclick=reloadMeshes;
$('loadDataset').onclick=()=>act('reload');
$('captureUE').onclick=()=>act('capture_ue');
function syncUeMetahumanDialog(capture){
  const dialog=$('ueMetahumanDialog'), choice=$('ueMetahumanChoice');
  if(capture?.status!=='awaiting_selection'){
    if(dialog.open)dialog.close();
    return;
  }
  if(dialog.dataset.job!==capture.id){
    dialog.dataset.job=capture.id;
    const options=capture.candidates.map(item=>{
      const label=capture.candidates.filter(other=>other.name===item.name).length>1
        ? `${item.name} · ${item.id}`:item.name;
      return new Option(label,item.id);
    });
    choice.replaceChildren(new Option('撮影対象を選択',''),...options);
  }
  $('startUeMetahuman').disabled=!choice.value;
  if(!dialog.open)dialog.showModal();
}
async function submitUeMetahuman(action){
  const capture=state?.ueCapture;
  const dialog=$('ueMetahumanDialog'), choice=$('ueMetahumanChoice');
  if(capture?.status!=='awaiting_selection'||dialog.dataset.pending)return;
  dialog.dataset.pending='true';
  $('startUeMetahuman').disabled=$('cancelUeMetahuman').disabled=choice.disabled=true;
  try{await rawCommand({action,job:capture.id,candidate:choice.value});}
  catch(e){notify(e);}
  finally{
    delete dialog.dataset.pending;
    $('startUeMetahuman').disabled=!choice.value;
    $('cancelUeMetahuman').disabled=choice.disabled=false;
  }
}
$('ueMetahumanChoice').onchange=()=>{$('startUeMetahuman').disabled=!$('ueMetahumanChoice').value;};
$('startUeMetahuman').onclick=()=>submitUeMetahuman('choose_ue_metahuman');
$('cancelUeMetahuman').onclick=()=>submitUeMetahuman('cancel_ue_selection');
$('ueMetahumanDialog').oncancel=event=>{
  event.preventDefault();
  if(!pendingButtons.has('startUeMetahuman'))$('cancelUeMetahuman').onclick(event);
};
$('restoreDatasetIndex').onclick=()=>act('restore_dataset_index');
$('loadNeutral').onclick=()=>act('neutral_import');
$('neutralCaptureDetail').onclick=()=>act('capture');
$('neutralPreview').onclick=()=>act('preview');
$('autoCodex').onclick=()=>act('auto_codex');
$('copyOppositeSettings').onclick=()=>act('copy_opposite_settings');
$('mirrorPose').onclick=()=>act('mirror');
$('makePrompt').onclick=()=>act('prompt');
function checkedPoses(){
  return state.poses.filter(pose=>checkedExpressions.has(pose));
}
function updateCheckedActions(){
  const empty=!checkedPoses().length;
  const fullBatch=$('runModel');
  const checkedModel=$('runCheckedModel');
  const checkedPrompt=$('makeCheckedPrompt');
  const emptyHint='表情一覧で1つ以上の表情にチェックを入れてください';
  checkedModel.disabled=empty||fullBatch.disabled;
  checkedModel.title=empty?emptyHint:fullBatch.disabled?fullBatch.title:'チェックした表情を一括造形';
  checkedPrompt.disabled=empty||state.busy;
  checkedPrompt.title=empty?emptyHint:state.busy?'別の処理を実行中です':'チェックした表情の造形プロンプトを出力';
}
$('poseList').addEventListener('change',event=>{
  const input=event.target;
  const pose=input.dataset.checkPose;
  if(!state?.poses.includes(pose))return;
  if(input.checked)checkedExpressions.add(pose);
  else checkedExpressions.delete(pose);
  updateCheckedActions();
});
$('makeCheckedPrompt').onclick=()=>act('prompt_checked',{checked_poses:checkedPoses()});
async function startModeling(all=false, scope={}){
  const target=operationTarget(all?'runModel':'runPoseModel');
  if(!await act(all?'prepare_sculpt_all':'prepare_sculpt',scope))return;
  if(target!==operationTarget(all?'runModel':'runPoseModel'))return notify('操作対象が変わったため造形を中止しました。');
  const check=all?state.sculptBatchPreflight:state.sculptPreflight;
  await act(all?'sculpt_all':'sculpt',{...scope,warning_token:check?.token||''});
}
$('runModel').onclick=()=>startModeling(true);
$('runCheckedModel').onclick=()=>startModeling(true,{checked_poses:checkedPoses()});
for(const [id,kind] of [['Eyes','eyes'],['Jaw','jaw']]){
  $('runRig'+id).onclick=()=>act('rig_start',{kind});
  $('promptRig'+id).onclick=()=>act('rig_prompt',{kind});
}
$('runPoseModel').onclick=()=>selected==='mouthClose'?act('derive_mouth_close'):startModeling(false);
$('mirrorShape').onclick=()=>act('mirror_shape');
$('makePosePrompt').onclick=()=>act('prompt');
async function startRevision(mode){
  const extra={pose:selected,revision_mode:mode,source_key:$('revisionSource').value};
  return startModeling(false,extra);
}
$('reviseShape').onclick=()=>startRevision('edit');
$('rebuildShape').onclick=()=>startRevision('rebuild');
$('applyRevision').onclick=()=>act('apply_revision',{source_key:$('revisionSource').value});
$('clearShapeHistory').onclick=async()=>{historyClearPending=true;renderStatus();try{await act('clear_shape_history');}finally{historyClearPending=false;renderStatus();}};
$('reloadShapeKeys').onclick=async()=>{historyClearPending='reload';renderStatus();try{await act('reload_shapes');}finally{historyClearPending=false;renderStatus();}};

let interruptedChoicePending='';
$('autoCreditResume').onchange=async()=>{creditRecoveryPending=$('autoCreditResume').checked;renderStatus();try{await act('set_auto_credit_resume',{enabled:creditRecoveryPending,job:state?.currentInterruptedJob});}finally{creditRecoveryPending=null;renderStatus();}};
$('resume').onclick=()=>{
  const job=state?.currentInterruptedJob;
  if(job&&!interruptedChoicePending)return act('resume',{job});
};
$('resumeSculptBatch').onclick=()=>act('resume',{batch_only:true});

function syncInterruptedJobs(snapshot){
  const options=snapshot.discardableJobs||[];
  const batch=['stopped','interrupted'].includes(snapshot.sculptBatch?.status);
  const select=$('interruptedJobTarget');
  const markup=options.map(job=>`<option value="${esc(job.id)}">${esc(interruptedJobLabel(job))}</option>`).join('')||'<option value="">中断ジョブなし</option>';
  if(select.innerHTML!==markup)select.innerHTML=markup;
  const pending=options.some(job=>job.id===interruptedChoicePending);
  select.value=pending?interruptedChoicePending:snapshot.currentInterruptedJob||'';
  select.disabled=snapshot.busy||!options.length||!!interruptedChoicePending;
  $('discardJobControls').style.display=options.length||batch?'flex':'none';
  const discardBlocked=snapshot.characterSceneConfirmed===false||snapshot.busy||!!interruptedChoicePending;
  $('discardJob').disabled=discardBlocked||!options.length;
  $('discardAllJobs').disabled=discardBlocked||(!options.length&&!batch);
  if(interruptedChoicePending){
    for(const id of ['resume','autoCreditResume'])$(id).disabled=true;
  }
}
$('interruptedJobTarget').onchange=async()=>{
  interruptedChoicePending=$('interruptedJobTarget').value;
  syncInterruptedJobs(state);
  try{await act('select_interrupted_job',{job:interruptedChoicePending});}
  finally{interruptedChoicePending='';renderStatus();syncInterruptedJobs(state);}
};
function interruptedJobLabel(job){
  const folderId=job.folder.split(/[\\/]/).pop();
  return `${job.pose}/${job.stage} 中/${folderId}`;
}
$('discardJob').onclick=async()=>{
  const job=state?.discardableJobs?.find(item=>item.id===$('interruptedJobTarget').value);
  if(!job)return;
  const rigNote=job.operation==='rig'?'\nシーンの骨とウエイトは保持します。':'';
  if(!window.confirm(`${interruptedJobLabel(job)}\nこの中断ジョブを破棄しますか？\nバックアップと途中データが削除され、このジョブは再開できなくなります。${rigNote}`))return;
  await act('discard_job',{job:job.id,confirmed:true});
};
$('discardAllJobs').onclick=async()=>{
  const options=state?.discardableJobs||[];
  const jobs=options.map(job=>job.id);
  const batch=['stopped','interrupted'].includes(state?.sculptBatch?.status);
  const rigNote=options.some(job=>job.operation==='rig')?'\nシーンの骨とウエイトは保持します。':'';
  if((!jobs.length&&!batch)||!window.confirm(`中断ジョブ ${jobs.length} 件をすべて破棄しますか？${batch?'\n中断中の一括造形も終了します。':''}\nバックアップと途中データが削除され、再開できなくなります。${rigNote}`))return;
  await act('discard_all_jobs',{jobs,batch,confirmed:true});
};
function renderPromptControls(){
  const input=$('directPrompt'), scope=state?.consultationScope;
  if(scope!==promptScope){
    if(promptScope)promptDrafts.set(promptScope,input.value);
    input.value=promptDrafts.get(scope)||'';
    promptScope=scope;
  }
  const request=promptRequests.get(scope);
  if(request&&state.consultationResult?.id===request.id){
    if(state.consultationResult.ok&&input.value===request.text&&promptEdits.get(scope)===request.edit){
      input.value='';
      promptJobs.delete(scope);
    }
    promptRequests.delete(scope);
  }
  const target=state?.steeringTarget;
  const settings=state?.consultationSettings||{};
  const models=state?.modelCatalogs?.codex||[];
  const model=settings.model||'', effort=settings.effort||'';
  const entry=models.find(row=>row.model===model);
  const labels={low:'低',medium:'中',high:'高',xhigh:'最高',max:'Max',ultra:'Ultra',minimal:'最小',none:'なし'};
  const missing=state?.projectStatus?.status==='missing';
  const reason=missing?'作業フォルダを選択してください':
    request||state?.consultationBusy?'Codexの返信を待っています':
    !state?.connection?.codex?'Codexに接続できません':
    model&&(!entry||(effort&&!entry.efforts.includes(effort)))?'個別相談のモデル・ウエイトを選び直してください':'';
  const modelOptions=['<option value="">既定</option>',...models.map(row=>`<option value="${esc(row.model)}">${esc(row.displayName)}</option>`)];
  if(model&&!entry)modelOptions.push(`<option value="${esc(model)}" disabled>${esc(model)}（利用不可）</option>`);
  const validEfforts=entry?.efforts||[];
  const effortOptions=['<option value="">既定</option>',...validEfforts.map(level=>`<option value="${esc(level)}">${labels[level]}</option>`)];
  if(effort&&!validEfforts.includes(effort))effortOptions.push(`<option value="${esc(effort)}" disabled>${esc(effort)}（利用不可）</option>`);
  for(const [id,html,value] of [['consultModel',modelOptions.join(''),model],['consultEffort',effortOptions.join(''),effort]]){
    const menu=$(id);
    if(menu._options!==html){menu.innerHTML=html;menu._options=html;}
    if(menu.value!==value)menu.value=value;
  }
  $('consultModel').disabled=missing||savingConsultationSettings;
  $('consultEffort').disabled=missing||savingConsultationSettings||!entry;
  const jobLabel=target?`造形中　${target.pose}（${target.model||'不明'} / ${labels[target.effort]||target.effort||'不明'}）`:'追加指示を送れる造形はありません';
  promptStatus.textContent=[jobLabel,reason].filter(Boolean).join('　');
  steerPrompt.title=target?'この造形へ入力内容を送ります':jobLabel;
  const blocked=promptSubmitting||missing||!input.value.trim();
  steerPrompt.disabled=blocked||!target;
  $('sendPrompt').disabled=blocked||!!reason||savingConsultationSettings;
}
$('directPrompt').oninput=()=>{
  promptEdits.set(promptScope,(promptEdits.get(promptScope)||0)+1);
  if(!$('directPrompt').value.trim())promptJobs.delete(promptScope);
  else if(!promptJobs.has(promptScope))promptJobs.set(promptScope,state?.steeringTarget?.id||null);
  renderPromptControls();
};
async function saveConsultationSettings(model,effort){
  savingConsultationSettings=true;
  renderPromptControls();
  try{await rawCommand({action:'consultation_settings',model,effort});}
  catch(error){notify(error);}
  finally{savingConsultationSettings=false;renderPromptControls();}
}
$('consultModel').onchange=event=>saveConsultationSettings(event.target.value,'');
$('consultEffort').onchange=event=>saveConsultationSettings($('consultModel').value,event.target.value);
$('stopJob').onclick=()=>act('stop');$('usageRefresh').onclick=()=>act('usage');
async function sendDirectPrompt(steering){
  const button=steering?steerPrompt:$('sendPrompt');
  if(button.disabled||promptSubmitting)return;
  const input=$('directPrompt'), text=input.value, scope=promptScope, edit=promptEdits.get(scope);
  const target=state?.steeringTarget, character_scope=state?.characterScope, request_id=crypto.randomUUID();
  if(steering&&(!target||(target.id!==promptJobs.get(scope)&&
      !window.confirm(`現在の造形「${target.pose}」へ追加指示を送りますか？`))))return;
  if(!steering)promptRequests.set(scope,{id:request_id,text,edit});
  promptSubmitting=true;
  renderPromptControls();
  try{
    await rawCommand({action:steering?'send':'consult_codex',text,request_id,target:target?.id,character_scope});
    if(steering&&scope===promptScope&&input.value===text&&promptEdits.get(scope)===edit){
      input.value='';
      promptJobs.delete(scope);
    }
  }catch(error){
    if(!steering)promptRequests.delete(scope);
    notify(error);
  }finally{
    promptSubmitting=false;
    renderPromptControls();
  }
}
$('sendPrompt').onclick=()=>sendDirectPrompt(false);
steerPrompt.onclick=()=>sendDirectPrompt(true);
for(const[id,source]of [['copyPrompt','directPrompt'],['copyHandoff','handoffPrompt']])$(id).onclick=()=>navigator.clipboard.writeText($(source).value).catch(e=>notify('コピー失敗: '+e.message));
$('savePrompt').onclick=()=>download('facial_forge_instruction.txt',$('directPrompt').value);
$('copyLog').onmousedown=e=>e.preventDefault();
$('copyLog').onclick=async()=>{try{await navigator.clipboard.writeText(selectableLog.textContent);}catch(error){selectableLog.focus();window.getSelection().selectAllChildren(selectableLog);notify('ログを選択しました。Ctrl+Cでコピーできます。');}};
$('saveLog').onmousedown=e=>e.preventDefault();
$('saveLog').onclick=()=>download('facial_forge_log.txt',selectableLog.textContent);
async function dotWindowAction(action){
  try{await rawCommand({action,run:state?.generationProgress?.dot_run,character_scope:state?.characterScope});}
  catch(error){notify(error);}
}
$('resumeDot').onclick=()=>dotWindowAction('resume_dot');
$('showDot').onclick=()=>dotWindowAction('show_dot');
$('saveHandoff').onclick=()=>download('facial_forge_'+(state.handoffTarget||'modeling')+'_prompt.md',$('handoffPrompt').value);
// Original three-stage vertical resizing, retained without prototype demo handlers.
let drag=null;for(const[id,target]of [['modelResize','upperStage'],['dockResize','bottomDock']]){
  const handle=$(id);if(!handle)continue;
  handle.onpointerdown=e=>{drag={id,target,y:e.clientY,height:$(target).getBoundingClientRect().height};handle.setPointerCapture(e.pointerId);};
  handle.onpointermove=e=>{if(drag?.id!==id)return;const h=drag.height+(e.clientY-drag.y)*(target==='bottomDock'?-1:1);if(target==='upperStage')upperHeight=h;else dockHeight=h;sizes();};
  handle.onpointerup=handle.onpointercancel=()=>drag=null;
}
loadingStage('ワークスペースを読み込み中…');
poll().then(()=>{if(state?.poses&&!recoveryRequired)return waitForWorkspaceImages();})
  .catch(notify).finally(()=>workspaceLoading.close());
setInterval(poll,900);

$('workFolder').oninput=()=>{workFolderDraft=$('workFolder').value;renderStatus();};
$('workFolder').onblur=()=>{if(workFolderDraft!==null&&workFolderDraft.trim())act('set_work_folder',{path:workFolderDraft});};
$('workFolder').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('workFolder').blur();}};
$('pickWorkFolder').onclick=()=>act('pick_work_folder');
$('openWorkFolder').onclick=()=>act('open_work_folder');
$('resetModelingInstructions').onclick=()=>act('reset_modeling_instructions');

function afterButtonPaint(){
  return new Promise(resolve=>{
    const fallback=setTimeout(resolve,100);
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      clearTimeout(fallback);
      resolve();
    }));
  });
}
function operationTarget(id){
  const parts=[state?.characterScope,state?.config?.workFolder,state?.config?.outputRoot,workFolderDraft];
  if(!['stopJob','usageRefresh','runModel','resume','discardJob','discardAllJobs','resumeSculptBatch'].includes(id))parts.push(selected);
  if(['applyRevision','reviseShape','rebuildShape'].includes(id))parts.push($('revisionSource').value);
  if(['runCheckedModel','makeCheckedPrompt'].includes(id))parts.push(checkedPoses());
  if(['resume','discardJob'].includes(id))parts.push(state?.currentInterruptedJob,$('interruptedJobTarget').value);
  if(!id||['approveAll','mirrorPose','regenAll'].includes(id)){
    parts.push(Object.values(state?.reviews?.[selected]?.views||{}).map(view=>view.selected));
  }
  if(id==='startUeMetahuman')parts.push($('ueMetahumanChoice').value);
  if(id==='runSelectedBatches')parts.push($('batchNumbers').value);
  if(id==='createCharacter')parts.push($('newCharacterName').value);
  return JSON.stringify(parts);
}
function markButtonPending(button, pending){
  pending.add(button);
  button.setAttribute('aria-busy','true');
  button.setAttribute('aria-disabled','true');
  button.classList.add('forgeButtonPending');
}
function addButtonFeedback(button,key){
  const handler=button.onclick;
  const existing=pendingButtons.get(key);
  if(existing)markButtonPending(button,existing);
  button.onclick=async function(event){
    if(button.disabled||pendingButtons.has(key))return;
    const pending=new Set();
    pendingButtons.set(key,pending);
    markButtonPending(button,pending);
    try{
      const target=operationTarget(button.id);
      await afterButtonPaint();
      if(workspaceLoading.open||button.disabled||target!==operationTarget(button.id))return notify('操作対象または状態が変わったため中止しました。');
      await handler.call(button,event);
    }catch(error){
      notify(error);
    }finally{
      for(const item of pending){
        item.classList.remove('forgeButtonPending');
        item.removeAttribute('aria-busy');
        item.removeAttribute('aria-disabled');
      }
      pendingButtons.delete(key);
    }
  };
}

style.textContent+=`
.forgeButtonPending{position:relative;color:transparent!important;cursor:wait}
.forgeButtonPending::after{content:'';position:absolute;top:50%;left:50%;width:14px;height:14px;margin:-7px;box-sizing:border-box;border:2px solid #6d8aaa;border-top-color:#eaf2ff;border-radius:50%;animation:forgeSpin .8s linear infinite}
@media(prefers-reduced-motion:reduce){.forgeButtonPending::after{animation-duration:2s}}
`;
for(const ids of [
  ['openWorkFolder'],['confirmCharacterScene'],['reloadMeshes','reloadCaptureMeshes'],
  ['loadDataset'],['captureUE'],['startUeMetahuman','cancelUeMetahuman'],['restoreDatasetIndex'],
  ['loadNeutral'],['neutralCaptureDetail'],['neutralPreview'],['autoCodex'],['copyOppositeSettings'],
  ['simulateBatch','runSelectedBatches','runAllBatches','generatePose','generatePoseAll','regenAll'],
  ['approveAll'],['mirrorPose'],['makePrompt','makePosePrompt'],['makeCheckedPrompt'],
  ['runModel','runCheckedModel','runPoseModel','reviseShape','rebuildShape'],
  ['runRigEyes','runRigJaw'],['promptRigEyes','promptRigJaw'],['mirrorShape'],['applyRevision'],
  ['clearShapeHistory','reloadShapeKeys'],['resume','resumeSculptBatch'],
  ['discardJob','discardAllJobs'],['stopJob'],['usageRefresh'],['sendPrompt'],['resetModelingInstructions'],
]){
  for(const id of ids)addButtonFeedback($(id),ids[0]);
}
