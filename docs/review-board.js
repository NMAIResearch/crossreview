// Purpose: display optional reviewer context and distinct declared reviewers from GitHub issues.
(function (root) {
  'use strict';
  const SHOWN = 12;
  const GUIDE = 'https://nmairesearch.com/crossreview/review.txt';
  const REPO = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;
  const SUBMISSION_FORM = ['Project domain (optional)', 'Repository URL', 'What it claims to do', 'Preferred supporting report (optional)',
    'AI tools used', 'Problems you already know about', 'Terms'];
  const NOTICE_FORM = ['Submission issue number', 'Review focus (optional)'];
  const REVIEW_FORM = ['Submission issue number', 'Your domain experience (optional)', "First pass, before reading the author's explanation",
    'Blocking problems', 'Other problems', "After reading the author's explanation", 'What you did not check', 'Tools used',
    'Supporting report type', 'Supporting report'];
  // White space as Python counts it. JavaScript's own trim and \s differ from that in six characters, and then this page
  // and tools/reciprocity.py could read two different boxes, addresses or numbers out of the same issue.
  const BLANK = /[\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/;
  function strip(text, edge = BLANK) {
    let from = 0, to = text.length;
    while (from < to && edge.test(text[from])) from++;
    while (to > from && edge.test(text[to - 1])) to--;
    return text.slice(from, to);
  }
  // As issue_field in tools/reciprocity.py: only the form's own headings, in form order, end a box.
  function field(body, label, form = SUBMISSION_FORM.includes(label) ? SUBMISSION_FORM : REVIEW_FORM) {
    const rows = String(body || '').split('\n'), headings = rows.map(row => row.startsWith('### ') ? strip(row.slice(4)) : null);
    const last = new Map(headings.map((heading, i) => [heading, i])), lines = [];
    let at = -1;
    rows.forEach((row, i) => {
      const next = form.indexOf(headings[i], at + 1);
      if (next > at && !form.slice(at + 1, next).some(name => last.get(name) >= i)) at = next;
      else if (at >= 0 && form[at] === label) lines.push(row);
    });
    const value = strip(lines.join('\n'));
    return value === '_No response_' ? '' : value;
  }
  // As parse_repo_url in tools/reciprocity.py: one GitHub address, or none.
  function repoAddress(body) {
    const found = new Set();
    for (const word of field(body, 'Repository URL').split(BLANK).filter(w => /github\.com/i.test(w))) {
      const match = /^(?:https?:\/\/)?(?:www\.)?github\.com\/([A-Za-z0-9-]{1,39})\/([A-Za-z0-9._-]{1,100})(?:[/?#].*)?$/i.exec(strip(word, /[<>]/));
      const name = match ? match[2].replace(/\.git$/, '') : '';
      if (['', '.', '..'].includes(name)) return null;
      found.add(`https://github.com/${match[1]}/${name}`);
    }
    return found.size === 1 ? [...found][0] : null;
  }
  // The line a visitor hands to an agent holds the number, the two main rules and the address, and no text of the author's but the names in that address.
  function agentLine(item) {
    if (!Number.isSafeInteger(item?.number) || item.number < 1) return null;
    const address = repoAddress(item.body);
    return address && `Read ${GUIDE} and help me review Crossreview submission #${item.number}. Do not run its code, and post nothing before I say yes. The project: ${address}`;
  }
  const labelsOf = issue => (issue.labels || []).map(l => typeof l === 'string' ? l : l.name);
  // A review counts once these boxes hold that many letters or digits, as SHORTEST and review_target in tools/reciprocity.py have it.
  const SHORTEST = {"First pass, before reading the author's explanation": 14, 'What you did not check': 8, 'Supporting report': 14};
  // As visible there: HTML comments do not count, because GitHub does not show them.
  const visible = text => text.replace(/<!--[\s\S]*?(?:-->|$)/g, '');
  const finished = issue => Object.entries(SHORTEST).every(([label, least]) => (visible(field(issue.body, label)).match(/[\p{L}\p{N}]/gu) || []).length >= least)
    && ['Human report', 'Agent report'].includes(field(issue.body, 'Supporting report type'));
  // The labels of a maintainer's check: ruled out beats everything, and cleared beats waiting.
  const ruledOut = issue => labelsOf(issue).includes('review-disqualified');
  const onHold = issue => !ruledOut(issue) && labelsOf(issue).includes('needs-maintainer-check') && !labelsOf(issue).includes('review-cleared');
  // Reads 12, #12 or a link to issue 12 of this repository, as tools/reciprocity.py does.
  function submissionNumber(issue, repo) {
    let raw = field(issue.body, 'Submission issue number', labelsOf(issue).includes('review-in-progress') ? NOTICE_FORM : REVIEW_FORM);
    if (BLANK.test(raw)) return null;
    const link = /^(?:https?:\/\/)?(?:www\.)?github\.com\/([A-Za-z0-9-]+\/[A-Za-z0-9._-]+)\/issues\/(\d+)(?:[/?#].*)?$/i.exec(raw);
    if (link && repo && link[1].toLowerCase() === repo.toLowerCase()) raw = link[2];
    return /^#?[1-9]\d{0,14}$/.test(raw) ? Number(raw.replace('#','')) : null;
  }
  function eligible(issue) {
    const labels=new Set(labelsOf(issue));
    return issue.state==='open' && labels.has('precheck-passed') && labels.has('credit-cleared')
      && !['precheck-pending','precheck-failed','credit-pending','needs-review-credit'].some(l=>labels.has(l));
  }
  const ownersOf = submission => [submission.user?.login, repoAddress(submission.body)?.split('/')[3]].map(name => String(name || '').toLowerCase());
  // Different people, by submission: never its author, the owner of its repository, a bot or a pull request.
  function peopleBySubmission(submissions, items, label, repo) {
    const own = new Map(submissions.map(s => [s.number, ownersOf(s)]));
    const result = new Map(submissions.map(s => [s.number, new Map()]));
    for (const item of items) {
      const number = submissionNumber(item, repo), login = item.user?.login;
      const labels = labelsOf(item);
      if (item.pull_request || item.user?.type === 'Bot' || !/^[A-Za-z0-9-]{1,39}$/.test(login || '')) continue;
      if (!labels.includes(label) || (label === 'review' && labels.includes('review-in-progress'))) continue;
      if (!result.has(number) || own.get(number).includes(login.toLowerCase())) continue;
      result.get(number).set(login.toLowerCase(), login);
    }
    return new Map([...result].map(([n,people]) => [n,[...people.values()]]));
  }
  const activeReviewers = (submissions, notices, repo) =>
    peopleBySubmission(submissions, notices.filter(n => n.state === 'open'), 'review-in-progress', repo);
  const postedReviewers = (submissions, reviews, repo) =>
    peopleBySubmission(submissions, reviews.filter(r => finished(r) && !ruledOut(r) && !onHold(r)), 'review', repo);
  const waitingReviewers = (submissions, reviews, repo) => peopleBySubmission(submissions, reviews.filter(r => finished(r) && onHold(r)), 'review', repo);
  // Not yet reviewed first, then the longest waiting.
  function inOrder(rows, posted) {
    const reviewed = item => posted?.get(item.number)?.length ? 1 : 0;
    return [...rows].sort((a, b) => reviewed(a) - reviewed(b) || a.number - b.number);
  }
  async function issues(repo, label, state, fetcher) {
    if (!REPO.test(repo)) throw new Error('Invalid repository');
    const found = [];
    for (let page = 1; page <= 10; page++) {
      const q = new URLSearchParams({labels:label,state,per_page:'100',page:String(page)});
      const response = await fetcher(`https://api.github.com/repos/${repo}/issues?${q}`);
      if (!response.ok) throw new Error('Issue list unavailable');
      const rows = await response.json();
      if (!Array.isArray(rows)) throw new Error('Unexpected issue response');
      found.push(...rows.filter(r => !r.pull_request));
      if (rows.length < 100) return found;
    }
    throw new Error('Issue list exceeds the verified page limit');
  }
  const titleOf = item => String(item.title || '').replace(/^\[(submission|review)\]\s*/i,'').trim();
  function link(text, href, className='') {
    const a=document.createElement('a');a.textContent=text;a.href=href;a.className=className;return a;
  }
  function paragraph(...parts) {
    const p=document.createElement('p');p.append(...parts);return p;
  }
  let settle;
  function forAgent(line, number) {
    const code=document.createElement('code'), button=document.createElement('button');
    const say=text=>{button.textContent=text;button.setAttribute('aria-label',`${text} (submission #${number})`)};
    code.textContent=line;button.type='button';say('Copy for your agent');
    button.onclick=async()=>{
      let answer='Copied';
      try {await navigator.clipboard.writeText(line);}
      catch {answer='Not copied: select the line instead';}
      // Only the button pressed last says so: the clipboard holds one line.
      settle?.();settle=()=>say('Copy for your agent');say(answer);
    };
    const p=paragraph(code,button);p.className='agent-line';return p;
  }
  const allOpen = repo => `https://github.com/${repo}/issues?`+new URLSearchParams({q:'is:issue is:open label:submission'});
  function entry(item, repo, title, perspective) {
    const li=document.createElement('li');
    li.append(link(title,`https://github.com/${repo}/issues/${item.number}`));
    if(perspective) li.append(paragraph(perspective));
    return li;
  }
  function renderSubmissions(el, all, repo, activity, posted, waiting) {
    const rows=inOrder(all.filter(eligible),posted).filter(r=>Number.isSafeInteger(r.number)&&r.number>0);
    if(!rows.length) {
      if(!all.length) el.replaceChildren('Nothing waiting. Be the first to submit.');
      else el.replaceChildren(paragraph(`${all.length} ${all.length===1?'submission is':'submissions are'} not ready yet. `,link('See on GitHub',allOpen(repo))));
      return;
    }
    const list=document.createElement('ul');
    for(const item of rows.slice(0,SHOWN)) {
      const domain=field(item.body,'Project domain (optional)'), n=String(item.number);
      const li=entry(item,repo,titleOf(item)||`#${n}`,domain&&`Domain: ${domain}`);
      const people=activity?.get(item.number), done=posted?.get(item.number)?.length;
      const reviewed=done===undefined?'Posted reviews unavailable.':done?`Reviewed by ${done} ${done===1?'person':'people'}.`:waiting?.get(item.number)?.length?'A posted review waits for a maintainer\'s check.':'No review posted yet.';
      const busy=people?`${people.length} ${people.length===1?'reviewer':'reviewers'} marked as reviewing${people.length?': '+people.map(x=>'@'+x).join(', '):''}.`:'Review activity unavailable.';
      const form=(template,title)=>`https://github.com/${repo}/issues/new?`+new URLSearchParams({template,title,submission:n});
      li.append(paragraph(`${reviewed} ${busy}`),paragraph(
        link('Pick up this review',form('start-review.yml',`[review in progress] #${n}`),'pick'),' ',
        link('Post your review',form('post-review.yml',`[review] #${n}`))));
      const line=agentLine(item);
      if(line) li.append(forAgent(line,n));
      list.append(li);
    }
    el.replaceChildren(list);
    if(rows.length>SHOWN) el.append(paragraph(`Showing ${SHOWN} of ${rows.length}. `,link('See all on GitHub',allOpen(repo))));
  }
  function renderReviews(el, all, repo, submissions) {
    // Only what counts or waits for a maintainer. Of a submission that is not open any more, the page does not know whose it is.
    const own=new Map(submissions.map(s=>[s.number,ownersOf(s)])), rows=all.filter(r=>finished(r)&&!ruledOut(r)&&!labelsOf(r).includes('review-in-progress')&&r.user?.type!=='Bot'&&submissionNumber(r,repo)!==null
      &&!own.get(submissionNumber(r,repo))?.includes(String(r.user?.login||'').toLowerCase()));
    if(!rows.length) {el.replaceChildren('No reviews yet.');return;}
    const list=document.createElement('ul'), titles=new Map(submissions.map(s=>[s.number,titleOf(s)]));
    for(const item of rows.slice(0,SHOWN)) {
      if(!Number.isSafeInteger(item.number) || item.number<1) continue;
      const own=titleOf(item), experience=field(item.body,'Your domain experience (optional)'), number=submissionNumber(item,repo);
      const li=entry(item,repo,/^#?\d*$/.test(own)?`Review by @${item.user?.login||'unknown'}`:own,experience&&`Reviewer perspective (self-described): ${experience}`);
      if(number) li.append(paragraph(`Review of submission #${number}${titles.get(number)?': '+titles.get(number):''}`));
      if(onHold(item)) li.append(paragraph('Waits for a maintainer\'s check.'));
      list.append(li);
    }
    el.replaceChildren(list);
  }
  async function mount({repo,open,done,fetcher=fetch}) {
    const [submissions,reviews,notices]=await Promise.allSettled([
      issues(repo,'submission','open',fetcher),issues(repo,'review','all',fetcher),issues(repo,'review-in-progress','open',fetcher)
    ]);
    const all=submissions.status==='fulfilled'?submissions.value:[];
    if(submissions.status==='fulfilled') renderSubmissions(open,all,repo,
      notices.status==='fulfilled'?activeReviewers(all,notices.value,repo):null,
      reviews.status==='fulfilled'?postedReviewers(all,reviews.value,repo):null,
      reviews.status==='fulfilled'?waitingReviewers(all,reviews.value,repo):null);
    else open.textContent='Live list unavailable right now. Browse the issues on GitHub instead.';
    if(reviews.status==='fulfilled') renderReviews(done,reviews.value,repo,all);
    else done.textContent='Live list unavailable right now. Browse the issues on GitHub instead.';
  }
  const api={forms:{'submit-work':SUBMISSION_FORM,'start-review':NOTICE_FORM,'post-review':REVIEW_FORM},field,submissionNumber,activeReviewers,postedReviewers,inOrder,issues,mount,eligible,repoAddress,agentLine};
  if(typeof module!=='undefined' && module.exports) module.exports=api;
  else root.CrossreviewBoard=api;
})(globalThis);
