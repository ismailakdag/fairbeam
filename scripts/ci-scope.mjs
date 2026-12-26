// Conservative CI planning. Unknown files or missing evidence run the full checks.
import {execFileSync} from 'node:child_process';
import {appendFileSync, readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

// Keep this list narrow. New scripts, workflow policy and mixed edits still qualify in full.
const prose = new Set([
  'AGENTS.md', 'python/README.md', 'scripts/LINUX-SOURCE.md',
  'scripts/experimental-periodic/README.md', 'scripts/experimental-periodic/native-bloch/README.md',
  'scripts/native-cpw/README.md', 'scripts/native-gpu-checks/README.md',
  'scripts/native-sheet-checks/README.md', 'scripts/native-sheet-checks/complex-impedance.md',
]);

export function classify(files) {
  const docsOnly = files.length > 0 && files.every(file =>
    prose.has(file) || /^agent-skills\/(?:[\w-]+\/)*[\w-]+\.md$/.test(file) ||
    /^(docs\/|landing\/|landing-src\/|examples\/drawings\/|examples\/reports\/)/.test(file) ||
    /^(README(?:\.[a-z]+)?\.md|CONTRIBUTING\.md|AI_POLICY\.md|LICENSE|CITATION\.cff)$/.test(file));
  const full = !docsOnly;
  // UI/TS edits can affect the Python geometry contract; keep native qualification for code.
  return {full, native: full};
}

// Drafts are an editing stage, not a qualification receipt. Changes to the CI policy
// itself must exercise the complete pipeline even when the PR is still a draft.
export function planPullRequest(files, draft) {
  const scope = classify(files);
  const policy = files.some(file => file.startsWith('.github/') ||
    /^scripts\/(?:ci-|check-ci-)/.test(file));
  const deferred = draft === true && scope.full && !policy;
  return {full: scope.full && !deferred, native: scope.native && !deferred,
    docs: !scope.full, deferred, reuse: false};
}

// Never let a refresh of the source, a deferred draft or an unknown event skip its checks.
export function canReusePrChecks(action, draft, plan) {
  if (plan.deferred || typeof draft !== 'boolean') return false;
  return action === 'reopened' || (action === 'ready_for_review' && !draft) ||
    (action === 'converted_to_draft' && draft);
}

// PR jobs check out a test merge, which can differ from the PR head. The API can
// omit PR references (e.g. on forks), so require the verified checkout in all cases.
function matchesPrRun(run, web, {scope, base, tree, number}) {
  if (!Array.isArray(web.steps) || !Array.isArray(run.pull_requests)) return false;
  const checks = web.steps.filter(s => /^Verify (docs|full) PR /.test(s.name));
  const passed = step => step.status === 'completed' && step.conclusion === 'success';
  if (checks.length !== 1 || !passed(checks[0])) return false;
  if (scope === 'docs') {
    const builds = web.steps.filter(s => s.name === 'Documentation and website build');
    if (builds.length !== 1 || !passed(builds[0])) return false;
  }
  const match = /^Verify (docs|full) PR ([1-9]\d*) base ([a-f0-9]{40}) tree ([a-f0-9]{40})$/.exec(checks[0].name);
  if (!match || match[1] !== scope || match[3] !== base || match[4] !== tree) return false;
  const pr = Number(match[2]);
  if (!Number.isSafeInteger(pr) || (number !== undefined && pr !== number)) return false;
  const refs = run.pull_requests;
  return refs.length === 0 || (refs.length === 1 && refs[0].number === pr &&
    refs[0].base?.sha === base && refs[0].head?.sha === run.head_sha);
}

export async function hasQualification(sha, repository, token, proof, request = fetch) {
  if (!token || !proof?.base || !proof.tree || !['full','docs'].includes(proof.scope)) return false;
  const docs = proof.scope === 'docs';
  // Only a merge can use a dispatch. verifiedMergeReuse already checked the head tree.
  const events = !docs && proof.number === undefined ? ['pull_request', 'workflow_dispatch'] : ['pull_request'];
  const get = async path => {
    const response = await request(`https://api.github.com/repos/${repository}/${path}`, {
      headers: {Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json'},
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error('CI evidence request failed');
    return await response.json();
  };
  try {
    for (const event of events) {
      const data = await get(`actions/workflows/ci.yml/runs?event=${event}&status=success&head_sha=${sha}&per_page=100`);
      for (const run of data.workflow_runs ?? []) {
        if (run.head_sha !== sha || run.event !== event || run.conclusion !== 'success' ||
            run.status !== 'completed' || run.path !== '.github/workflows/ci.yml') continue;
        const data = await get(`actions/runs/${run.id}/jobs?filter=latest&per_page=100`);
        if (!Array.isArray(data.jobs) || data.total_count !== data.jobs.length || data.total_count > 100) continue;
        const passed = ['plan', 'web', 'windows', 'gate'].every(name => {
          const jobs = data.jobs.filter(job => job.name === name);
          const expected = docs && name === 'windows' ? 'skipped' : 'success';
          return jobs.length === 1 && jobs[0].status === 'completed' && jobs[0].conclusion === expected;
        });
        if (passed && (event === 'workflow_dispatch' ||
            matchesPrRun(run, data.jobs.find(job => job.name === 'web'), proof))) return true;
      }
    }
  } catch { /* Missing or ambiguous evidence must run the checks, never skip them. */ }
  return false;
}

export async function verifiedMergeReuse(head, git, hasSuccessfulPrRun) {
  const parents = git(['rev-list', '--parents', '-n', '1', head]).trim().split(/\s+/);
  if (parents.length !== 3) return false;
  const tested = parents[2];
  const tree = git(['rev-parse', `${head}^{tree}`]).trim();
  if (tree !== git(['rev-parse', `${tested}^{tree}`]).trim()) return false;
  return await hasSuccessfulPrRun(tested, parents[1], tree);
}

async function run() {
  const git = args => execFileSync('git', args, {encoding:'utf8', maxBuffer:16*1024*1024});
  const changed = (a, b) => git(['diff', '--no-renames', '--name-only', '-z', a, b, '--']).split('\0').filter(Boolean);
  const {GITHUB_REPOSITORY: repo, GITHUB_TOKEN: token} = process.env;
  const event = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, 'utf8'));
  const kind = process.env.GITHUB_EVENT_NAME;
  let result = {full:true, native:true, docs:false, deferred:false, reuse:false, reason:'Manual or unknown event: full qualification'};
  try {
    if (kind === 'pull_request') {
      const pr = event.pull_request;
      const base = git(['merge-base', pr.base.sha, pr.head.sha]).trim();
      const files = changed(base, pr.head.sha);
      result = {...planPullRequest(files, pr.draft), reason:`Pull request: ${files.length} changed paths`};
      if (result.deferred) result.reason += '; draft editing checks only, full qualification deferred until ready or manual dispatch';
      if (canReusePrChecks(event.action, pr.draft, result) && Number.isSafeInteger(pr.number)) {
        const tree = git(['rev-parse', `${process.env.GITHUB_SHA}^{tree}`]).trim();
        const proof = {scope: result.docs ? 'docs' : 'full', number: pr.number, base: pr.base.sha, tree};
        if (await hasQualification(pr.head.sha, repo, token, proof)) {
          result.reuse = true;
          result.reason = 'Required checks already passed on this PR base, head and tree';
        }
      }
    } else if (kind === 'push') {
      const scope = classify(changed(event.before, process.env.GITHUB_SHA));
      const reuse = await verifiedMergeReuse(process.env.GITHUB_SHA, git, (sha, base, tree) =>
        base === event.before && hasQualification(sha, repo, token, {scope: scope.full ? 'full' : 'docs', base, tree}));
      if (reuse) result = {full:false, native:false, reuse:true, reason:'Merge tree matches a successful run for this scope'};
      else result = {...scope, docs: !scope.full, deferred:false, reuse:false,
        reason: scope.full ? 'No identical fully qualified PR/dispatch tree: full qualification' : 'Documentation-only push: web/site qualification'};
    }
  } catch {
    result = {full:true, native:true, docs:false, deferred:false, reuse:false, reason:'Planning evidence unavailable: full qualification'};
  }
  for (const key of ['full','native','reuse','docs','deferred']) appendFileSync(process.env.GITHUB_OUTPUT, `${key}=${result[key] === true}\n`);
  console.log(JSON.stringify(result));
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `### CI plan\n${result.reason}\n\nFull browser/web: ${result.full}; native Python/smoke: ${result.native}; reused checks: ${result.reuse}; deferred draft: ${result.deferred === true}.\n${result.deferred ? '\nThis green draft run is NOT full merge/release qualification. Mark the PR ready or dispatch ci on this branch, wait for success, then merge the frozen SHA.\n' : ''}`);
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await run();
