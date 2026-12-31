// Purpose: exercise trusted workflow scripts against API fixtures without remote writes.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
function scripts(name){
  const lines=fs.readFileSync(path.join(__dirname,'../.github/workflows',name),'utf8').split('\n'),result=[];
  for(let i=0;i<lines.length;i++)if(/^\s+script: \|$/.test(lines[i])){
    const depth=lines[i].search(/\S/)+2,body=[];
    while(++i<lines.length && (!lines[i].trim() || lines[i].search(/\S/)>=depth))body.push(lines[i].slice(depth));
    i--;result.push(body.join('\n'));
  }
  return result;
}
const [pending,report]=scripts('precheck.yml'),[creditPending,refresh,tell]=scripts('credit.yml');
const source=name=>fs.readFileSync(path.join(__dirname,'../.github/workflows',name),'utf8');
// GitHub's expression language reads like JavaScript apart from the label list and the function names.
function expression(name,key,github){
  const text=source(name).match(new RegExp('^ +'+key+': (.+)$','m'))[1];
  const contains=(list,item)=>list.includes(item),format=(t,...v)=>t.replace(/\{(\d)\}/g,(_,i)=>v[i]);
  const evaluate=code=>new vm.Script(code.replaceAll('labels.*.name','labels.map(l=>l.name)')).runInNewContext({github,contains,format});
  return text.includes('${{')?text.replace(/\$\{\{(.+?)\}\}/g,(_,code)=>evaluate(code)):evaluate(text);
}
const event=(action,labels,label,run_id=777)=>({event_name:'issues',run_id,event:{action,label:label&&{name:label},issue:{number:12,labels:labels.map(name=>({name}))}}});
async function run(script,{body='same',env={},files={},labels=['precheck-pending'],items=[],number=12,eventName='issues',refuse=[]}={}){
  const calls=[];
  const methods={get:async()=>({data:{body,labels:labels.map(name=>({name}))}}),listForRepo:()=>{},addLabels:async p=>calls.push(['add',p]),removeLabel:async p=>calls.push(['remove',p]),createComment:async p=>{if(refuse.includes(p.issue_number))throw Error('gone');calls.push(['comment',p])},listComments:()=>{}};
  const ctx={github:{rest:{issues:methods},paginate:async(list,p)=>{if(list===methods.listComments)calls.push(['read',p]);return items}},context:{eventName,repo:{owner:'fixture',repo:'fixture'},issue:{number}},core:{notice:m=>calls.push(['notice',m]),warning:m=>calls.push(['warning',m])},require:n=>{assert.equal(n,'fs');return {existsSync:n=>n in files,readFileSync:n=>{if(!(n in files))throw Error('Missing fixture file');return files[n]}}},process:{env:{BODY:'same',...env}}};
  await new vm.Script('(async()=>{'+script+'})()').runInNewContext(ctx);
  return calls;
}
test('pre-check marks pending before removing a previous pass',async()=>{
  const calls=await run(pending,{labels:['precheck-passed']});assert.equal(calls[0][0],'add');assert.equal(calls[0][1].labels[0],'precheck-pending');assert.equal(calls[1][1].name,'precheck-passed');
});
test('missing clone or report never records a pass',async()=>{
  const calls=await run(report,{env:{URL:'https://github.com/fixture/repo'}});assert(calls.some(([a,p])=>a==='add'&&p.labels[0]==='precheck-failed'));assert(!calls.some(([a,p])=>a==='add'&&p.labels[0]==='precheck-passed'));
});
test('edited body cannot clear the pending check',async()=>{
  const calls=await run(report,{body:'changed',env:{URL:'https://github.com/fixture/repo',CODE:'0'},files:{'precheck.md':'pass'}});assert.equal(calls.length,1);assert.equal(calls[0][0],'notice');
});
test('completed pre-check records its exact commit and clears pending',async()=>{
  const calls=await run(report,{env:{URL:'https://github.com/fixture/repo',CODE:'0'},files:{'precheck.md':'pass','reviewed-commit.txt':'a'.repeat(40)+'\n'}});assert(calls.some(([a,p])=>a==='comment'&&p.body.includes('a'.repeat(40))));assert(calls.some(([a,p])=>a==='add'&&p.labels[0]==='precheck-passed'));assert(calls.some(([a,p])=>a==='remove'&&p.name==='precheck-pending'));
});
test('credit check marks submissions pending before recomputation',async()=>{
  const calls=await run(creditPending,{items:[{number:12}]});assert.equal(calls[0][1].labels[0],'credit-pending');
});
test('new review clears owed credit and then clears pending',async()=>{
  const calls=await run(refresh,{files:{'credit.json':JSON.stringify({alice:{ok:true,eligible_submissions:[12]}})},items:[{number:12,user:{login:'Alice'},labels:[{name:'needs-review-credit'},{name:'credit-pending'}]}]});assert.equal(calls[0][1].name,'needs-review-credit');assert.equal(calls[1][1].labels[0],'credit-cleared');assert.equal(calls.at(-1)[1].name,'credit-pending');
});
test('revoked credit removes clearance before releasing pending state',async()=>{
  const calls=await run(refresh,{files:{'credit.json':JSON.stringify({alice:{ok:false,eligible_submissions:[1]}})},items:[{number:12,user:{login:'alice'},labels:[{name:'credit-cleared'},{name:'credit-pending'}]}]});assert.equal(calls[0][1].name,'credit-cleared');assert.equal(calls[1][1].labels[0],'needs-review-credit');assert.equal(calls.at(-1)[1].name,'credit-pending');
});
test('missing ledger identity refuses instead of assuming eligibility',async()=>{
  await assert.rejects(run(refresh,{files:{'credit.json':'{}'},items:[{number:12,user:{login:'alice'},labels:[{name:'credit-pending'}]}]}),/absent/);
});
test('a failed check names the repository and says how to be checked again',async()=>{
  const comment=async options=>(await run(report,options)).find(([a])=>a==='comment')[1].body;
  const URL='https://github.com/fixture/repo',again=/edit this submission.+the check.* runs again\. Do not open a new submission\./is;
  const failed=await comment({env:{URL,CODE:'1'},files:{'precheck.md':'fail','reviewed-commit.txt':'b'.repeat(40)}});
  assert.match(failed,again);assert(failed.includes('Checked: '+URL+', default branch, commit `'+'b'.repeat(40)+'`.'));
  const unfinished=await comment({env:{URL,CODE:'124'},files:{'precheck.md':''}});
  assert.match(unfinished,again);assert(unfinished.includes(URL));assert(unfinished.includes('no pass is recorded. Check that the address opens'));
  const missing=await comment({});assert.match(missing,/box "Repository URL"/);assert.match(missing,/The check then runs again\. Do not open a new submission\./);
  const passed=await comment({env:{URL,CODE:'0'},files:{'precheck.md':'pass'}});
  assert(passed.includes('Checked: '+URL));assert.doesNotMatch(passed,/runs again/);
});
test('a cancelled check reports nothing',()=>{
  assert.match(source('precheck.yml'),/- name: Report\n +if: \$\{\{ !cancelled\(\) \}\}\n/);assert.doesNotMatch(source('precheck.yml'),/always\(\)/);
});
test('a skipped pre-check run has a group of its own',()=>{
  const group=(...a)=>expression('precheck.yml','group',event(...a));
  for(const real of [['opened',['submission']],['edited',['submission']],['reopened',['submission']],['labeled',['submission'],'submission']])assert.equal(group(...real),'crossreview-precheck-12');
  assert.equal(group('labeled',['submission','question'],'question'),'crossreview-precheck-777');
});
test('a skipped credit run has a group of its own',()=>{
  for(const [real,...a] of [[true,'opened',['submission']],[true,'closed',['review']],[true,'labeled',['review'],'review'],[true,'unlabeled',[],'submission'],
    [true,'labeled',['review','review-in-progress'],'review-in-progress'],[true,'unlabeled',['review'],'review-in-progress'],[false,'labeled',['review-in-progress'],'review-in-progress'],
    [false,'labeled',['submission'],'question'],[false,'opened',['review-in-progress']],[false,'edited',[]]]){
    assert.equal(expression('credit.yml','if',event(...a)),real,a.join(' '));
    assert.equal(expression('credit.yml','group',event(...a)),real?'crossreview-credit':'crossreview-credit-skipped-777',a.join(' '));
  }
  assert.equal(expression('credit.yml','group',{event_name:'workflow_dispatch',run_id:1,event:{}}),'crossreview-credit');
});
const missing=(...rows)=>({'uncounted.json':JSON.stringify(rows.map(([number,comments])=>({number,comments,reason:'The box "What you did not check" is empty.'})))});
test('a reviewer is told once what a review still needs',async()=>{
  const first=await run(tell,{files:missing([5,0])});assert.deepEqual(first.map(([a])=>a),['comment']);assert.equal(first[0][1].issue_number,5);
  const {body}=first[0][1];assert.match(body,/does not earn credit yet\. The box "What you did not check" is empty\. Edit this review to put it right\. The check then runs again\.$/);
  const again=items=>run(tell,{files:missing([5,1]),number:5,items});
  assert.deepEqual((await again([{user:{type:'Bot'},body}])).map(([a])=>a),['read']);
  assert.deepEqual((await again([{user:{type:'Bot'},body:'another reason'},{user:{type:'User'},body}])).map(([a])=>a),['read','comment']);
  assert.equal((await run(tell,{files:missing()})).length,0);
});
test('reviews with comments cost no request in the runs of others',async()=>{
  const calls=await run(tell,{files:missing(...Array.from({length:50},(_,i)=>[100+i,1]),[5,0]),number:12});
  assert.deepEqual(calls.map(([a,p])=>[a,p.issue_number]),[['comment',5]]);
  assert.equal((await run(tell,{files:missing([100,1],[101,1]),eventName:'workflow_dispatch',number:undefined})).filter(([a])=>a==='read').length,2);
});
test('one review that is gone does not keep the others from being told',async()=>{
  const calls=await run(tell,{files:missing([5,0],[6,0]),refuse:[5]});
  assert.deepEqual(calls.map(([a,p])=>a==='warning'?p:p.issue_number),['Review #5: gone',6]);
});
