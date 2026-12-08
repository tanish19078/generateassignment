/* ==========================================================================
   PractiGen V6 — Core Frontend Controller
   Wired to Flask backend APIs: /api/parse, /api/generate, /api/download
   ========================================================================== */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);
const byId = (id) => document.getElementById(id);

function createDefaultConfig() {
  return {
    mode: null, mainMode: null, projectSubmode: null,
    baseUrl: '', model: '', apiKey: '',
    termUser: 'student', termHost: 'ubuntu', codeLang: 'c', jevQualityGate: false
  };
}

function createIdleValidation(status = 'idle', errors = []) {
  return { status, errors, missingFields: [], warnings: [], generationNeeded: [] };
}

function createEmptyProjectFileState() {
  return {
    rawContext: '', prompt: '', normalized: null,
    validation: createIdleValidation(),
    report: null, completedSections: {}, sectionParts: {},
    images: [], generationStatus: 'idle'
  };
}

/* ============================
   STATE & CONSTANTS
   ============================ */
const state = {
  currentView: 'dashboard',
  currentStep: 0,
  config: createDefaultConfig(),
  aimsText: '',
  experiments: [],
  isGenerating: false,
  generationComplete: false,
  expandedExps: new Set(),
  refiningExp: null,
  projectFile: createEmptyProjectFileState(),
};

const sampleAims = `Write a C program to implement FCFS CPU scheduling algorithm
---
Write a C program to implement SJF (Non-preemptive) CPU scheduling algorithm
---
Write a shell script to calculate factorial of a number
---
Write a C program to simulate Banker's Algorithm for deadlock avoidance
---
Write a shell script to check whether a given string is a palindrome
---
Write a C program to implement Round Robin CPU scheduling algorithm`;

/* ============================
   EXPORT / DOWNLOAD UTILITIES
   ============================ */
const MAX_RAW_EXPORT_BYTES = 2_750_000;
const MAX_COMPRESSED_EXPORT_BYTES = 3_500_000;
const EXPORT_PROFILES = [
  { lines: 28, chars: 120 },
  { lines: 14, chars: 100 },
  { lines: 8, chars: 90 }
];
const DOWNLOAD_BTN_HTML = '<i aria-hidden="true" class="fas fa-cloud-arrow-down"></i> DOWNLOAD DOCUMENT';

function compactOutputForExport(output, profile) {
  const lines = String(output || '').split('\n');
  let shortened = lines.length > profile.lines;
  const compacted = lines.slice(0, profile.lines).map((line) => {
    if (line.length <= profile.chars) return line;
    shortened = true;
    return `${line.slice(0, profile.chars - 3)}...`;
  });
  if (shortened) compacted.push(`[Output shortened for export. Showing first ${profile.lines} lines.]`);
  return compacted.join('\n');
}

function expIsCn(exp) {
  return exp.detectedMode === 'cn' || Boolean(exp.cn);
}

function expIsOs(exp) {
  if (expIsCn(exp)) return false;
  return state.config.mode === 'os' || (Array.isArray(exp.steps) && exp.steps.length > 0);
}

function packExperimentForExport(exp, profile) {
  const base = { aim: exp.aim, concept: exp.theory, caption: exp.caption || 'Experiment Output' };
  if (expIsCn(exp)) return { mode: 'cn', aim: exp.aim, profile: exp.cn.profile };
  if (expIsOs(exp)) {
    return {
      ...base,
      steps: (exp.steps || []).map((step) => ({
        num: step.num,
        explanation: step.explanation,
        command: step.command,
        output: compactOutputForExport(step.output, profile)
      }))
    };
  }
  return { ...base, code: exp.code, output: compactOutputForExport(exp.output, profile) };
}

function getDownloadExperiments(profile) {
  return state.experiments
    .filter(e => e.status === 'complete')
    .map(exp => packExperimentForExport(exp, profile));
}

function getExportUnitCount() {
  return state.experiments.filter(e => e.status === 'complete').reduce((count, exp) => {
    if (expIsCn(exp)) return count + exp.cn.figures.length;
    return count + (expIsOs(exp) ? Math.max((exp.steps || []).length, 1) : 1);
  }, 0);
}

function getDownloadPayload(settings) {
  let lastResult = null;
  const unitCount = getExportUnitCount();
  const startIndex = unitCount > 450 ? 2 : unitCount > 300 ? 1 : 0;

  for (const profile of EXPORT_PROFILES.slice(startIndex)) {
    const payload = { experiments: getDownloadExperiments(profile), settings, mode: state.config.mode };
    const body = JSON.stringify(payload);
    const bytes = new Blob([body]).size;
    lastResult = { payload, body, bytes, profile, unitCount };
    if (bytes <= MAX_RAW_EXPORT_BYTES) return lastResult;
  }
  return lastResult;
}

async function gzipText(text) {
  if (!('CompressionStream' in window)) return null;
  const compressedStream = new Blob([text]).stream().pipeThrough(new CompressionStream('gzip'));
  return await new Response(compressedStream).arrayBuffer();
}

async function getDownloadRequest(downloadPayload) {
  const compressed = await gzipText(downloadPayload.body);
  if (!compressed) {
    if (downloadPayload.bytes > MAX_RAW_EXPORT_BYTES) {
      throw new Error('This browser cannot compress a large export payload. Update Chrome/Edge and try again.');
    }
    return { body: downloadPayload.body, headers: { 'Content-Type': 'application/json' }, compressedBytes: null };
  }
  if (compressed.byteLength > MAX_COMPRESSED_EXPORT_BYTES) {
    throw new Error(`Compressed export is still too large (${Math.round(compressed.byteLength / 1024)} KB). Reduce generated output length and retry.`);
  }
  return {
    body: compressed,
    headers: { 'Content-Type': 'application/json', 'X-Content-Encoding': 'gzip' },
    compressedBytes: compressed.byteLength
  };
}

function postJson(url, body, signal) {
  const opts = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  if (signal) opts.signal = signal;
  return fetch(url, opts);
}

async function postBlobDownload(url, req, filename, fallbackError) {
  const res = await fetch(url, { method: 'POST', headers: req.headers, body: req.body });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(errData.error || fallbackError);
  }
  triggerBlobDownload(await res.blob(), filename);
}

function triggerBlobDownload(blob, filename) {
  const urlApi = window.URL || URL;
  const url = urlApi.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild?.(a);
  a.click();
  a.remove();
  setTimeout(() => urlApi.revokeObjectURL(url), 1000);
}

function showDownloadSuccess(button, message, logMessage = message) {
  button.style.display = 'none';
  const banner = byId('downloadSuccess');
  banner.style.display = 'block';
  banner.style.animation = 'fadeSlideIn 0.4s ease';
  launchConfetti();
  showToast('success', message);
  addExportLog(logMessage, 'success');
  setTimeout(() => {
    button.disabled = false;
    button.innerHTML = DOWNLOAD_BTN_HTML;
    button.style.display = 'flex';
    banner.style.display = 'none';
  }, 5000);
}

function getSettings() {
  const fmtImgW = parseFloat($('#fmtImgW').value) || 85;
  const fmtTermW = parseFloat($('#fmtTermW').value) || 90;
  return {
    fontName: $('#fmtFont').value,
    bodySize: $('#fmtBody').value,
    headingSize: $('#fmtHeading').value,
    codeSize: $('#fmtCode').value,
    captionSize: '10',
    imageWidth: ((fmtImgW / 100) * 6.0).toFixed(1),
    terminalImgWidth: Math.round((fmtTermW / 100) * 650),
    student: state.config.student || {},
    outputFilename: state.config.mode === 'cn' ? 'Computer_Networks_Practical_File.docx' : 'Generated_Practical_File.docx'
  };
}

/* ============================
   NAVIGATION
   ============================ */
const viewStepMap = { setup: 1, aims: 2, generation: 3, review: 4, export: 5 };

function navigate(view) {
  if (!['dashboard', ...Object.keys(viewStepMap)].includes(view)) return;
  if (state.isGenerating && view !== 'generation') stopGeneration();

  state.currentView = view;
  $$('.view').forEach(v => v.classList.remove('active'));
  byId('view-' + view)?.classList.add('active');

  $$('.nav-item').forEach(n => n.classList.remove('active'));
  $(view === 'dashboard' ? '[data-view="dashboard"]' : '[data-view="pipeline"]').classList.add('active');

  const step = viewStepMap[view] || 0;
  state.currentStep = step;
  byId('phase-stepper').style.display = step > 0 ? 'flex' : 'none';
  updateStepper(step);

  if (view === 'dashboard') initDashboard();
  if (view === 'aims') renderProjectWorkspace();
  if (view === 'review') renderReview();
  if (view === 'export') renderExport();
  if (view === 'generation') scrollTerminalToBottom('genTerminal');

  closeSidebar();
  document.title = `${view === 'dashboard' ? 'Workspace' : view[0].toUpperCase() + view.slice(1)} — PractiGen`;
  byId('content').focus?.({ preventScroll: true });
  window.scrollTo?.({ top: 0, behavior: 'instant' });
}

function navigateStep(view) {
  if (view === 'setup') return navigate('setup');
  if (view === 'aims') return proceedToAims();
  const ready = state.config.mode === 'project'
    ? Boolean(state.projectFile.report)
    : state.experiments.some(exp => exp.status === 'complete');
  if ((view === 'review' || view === 'export') && ready) return navigate(view);
  if (view === 'generation' && (state.isGenerating || ready || state.projectFile.generationStatus === 'failed' || state.experiments.length)) return navigate(view);
  showToast('info', 'Generate your content first. Your next step is available below.');
}

function navigateToPipeline() {
  navigate(state.currentView === 'dashboard' ? 'setup' : state.currentView);
}

function updateStepper(activeStep) {
  $$('.step-item').forEach(el => {
    const s = parseInt(el.dataset.step);
    el.classList.remove('completed', 'active');
    if (s < activeStep) el.classList.add('completed');
    else if (s === activeStep) el.classList.add('active');
    if (s === activeStep) el.setAttribute('aria-current', 'step');
    else el.removeAttribute?.('aria-current');
  });
  $$('.step-line').forEach(el => el.classList.toggle('completed', parseInt(el.dataset.line) < activeStep));
  revealActiveStep();
}

function revealActiveStep() {
  const stepper = byId('phase-stepper');
  const active = $('.step-item.active');
  if (!active || stepper.scrollWidth <= stepper.clientWidth || !stepper.getBoundingClientRect) return;
  const item = active.getBoundingClientRect();
  const bounds = stepper.getBoundingClientRect();
  stepper.scrollLeft += item.left - bounds.left - (stepper.clientWidth - item.width) / 2;
}

/* ============================
   SIDEBAR MOBILE & TOASTS
   ============================ */
function setSidebarOpen(open) {
  byId('sidebar').classList.toggle('open', open);
  byId('sidebar-overlay').classList.toggle('open', open);
  const menu = byId('workspace-menu');
  menu.setAttribute('aria-expanded', String(open));
  menu.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
}
function openSidebar() { setSidebarOpen(true); }
function closeSidebar() { setSidebarOpen(false); }
function toggleWorkspaceMenu() { setSidebarOpen(!byId('sidebar').classList.contains('open')); }

const TOAST_ICONS = { success: 'fa-circle-check', error: 'fa-circle-xmark', info: 'fa-circle-info', warn: 'fa-triangle-exclamation' };
function showToast(type, message) {
  const container = byId('toast-container');
  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  const icon = document.createElement('i');
  icon.className = `fas ${TOAST_ICONS[type] || TOAST_ICONS.info}`;
  const text = document.createElement('span');
  text.textContent = String(message || '');
  toast.appendChild(icon);
  toast.appendChild(text);
  container.appendChild(toast);
  setTimeout(() => {
    toast.classList.add('removing');
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}

/* ============================
   DASHBOARD
   ============================ */
function initDashboard() {
  const h = new Date().getHours();
  byId('greeting').textContent = (h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening') + '.';
  renderRecentSessions();
}

function savedHasProject(saved) {
  const proj = saved?.config?.mode === 'project' ? saved.projectFile : null;
  return Boolean(proj && (proj.report || proj.normalized || proj.rawContext));
}

function renderRecentSessions() {
  const container = byId('recent-sessions');
  if (!container) return;

  const saved = readSavedSession();
  const exps = Array.isArray(saved?.experiments) ? saved.experiments : [];
  const hasProject = savedHasProject(saved);
  if (exps.length === 0 && !hasProject) {
    container.innerHTML = `
      <div class="empty-session"><i aria-hidden="true" class="far fa-folder-open"></i><div>
        <h4>A fresh start.</h4><p>Create your first file above. Your latest session will appear here.</p>
      </div></div>`;
    return;
  }

  const savedProject = hasProject ? saved.projectFile : null;
  const done = hasProject ? (savedProject.report ? 1 : 0) : exps.filter(e => e.status === 'complete').length;
  const mode = saved.config?.mode || 'coding';
  const isProject = mode === 'project';
  const title = isProject
    ? (savedProject.report?.title || savedProject.normalized?.project?.title || 'Project report')
    : (exps[0]?.aim || 'Practical session');
  const when = saved.savedAt
    ? new Date(saved.savedAt).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : 'recently';
  const progress = isProject
    ? (done ? 'Report ready' : `${Object.keys(savedProject.completedSections || {}).length} sections saved`)
    : `${done} of ${exps.length} experiments ready`;

  container.innerHTML = `
    <div class="session-row">
      <span class="session-icon"><i aria-hidden="true" class="fas ${isProject ? 'fa-folder-open' : mode === 'os' ? 'fa-terminal' : 'fa-code'}"></i></span>
      <div class="session-info"><strong>${escapeHtml(title)}</strong><p>${escapeHtml(progress)} &middot; ${escapeHtml(when)}</p></div>
      <div class="action-row"><button class="btn btn-dark" onclick="restoreSession()">Resume <i aria-hidden="true" class="fas fa-arrow-right"></i></button><button class="btn btn-ghost" onclick="clearSession()">Clear</button></div>
    </div>`;
}

function startNewProject(mainMode = null) {
  resetProjectSequences();
  state.config = createDefaultConfig();
  state.aimsText = '';
  state.experiments = [];
  state.isGenerating = false;
  state.generationComplete = false;
  state.projectFile = createEmptyProjectFileState();
  state.expandedExps.clear();

  byId('aimsEditor').value = '';
  byId('projectContextInput').value = '';
  updateEditorDisplay();

  $$('.mode-card').forEach(c => c.classList.remove('selected'));
  selectMode(null);
  loadFromLocalStorage();
  if (mainMode) selectMainMode(mainMode);
  navigate('setup');
}

/* ============================
   SETUP
   ============================ */
const MODE_LABELS = { project: 'PROJECT REPORT', coding: 'PROGRAMMING LAB', os: 'OS PRACTICAL', cn: 'COMPUTER NETWORKS', auto: 'CUSTOM / MIXED' };
const MODE_SUMMARIES = { project: 'Your project, documented.', coding: 'Your practical, explained.', os: 'Commands with context.', cn: 'A consistent network plan.', auto: 'Every aim, in its format.' };

function selectMainMode(mainMode) {
  if (mainMode === 'project') selectMode('project');
  else if (mainMode === 'lab') selectMode('coding');
  else if (mainMode === 'custom') selectMode(state.config.customStyle || 'os');
}

function selectMode(mode) {
  if (state.config.mode === 'project' && mode !== 'project') cancelProjectGeneration();
  state.config.mode = mode;
  state.config.mainMode = mode === 'project' ? 'project' : mode === 'coding' ? 'lab' : mode ? 'custom' : null;
  if (['os', 'cn', 'auto'].includes(mode)) state.config.customStyle = mode;

  $$('.mode-card').forEach(card => {
    const selected = card.dataset.mode === state.config.mainMode;
    card.classList.toggle('selected', selected);
    card.setAttribute('aria-pressed', String(selected));
  });

  const projectMode = mode === 'project';
  const cnMode = mode === 'cn';
  const visibility = [
    ['custom-file-options', state.config.mainMode === 'custom'],
    ['setupEmptyHint', !mode],
    ['connection-card', !cnMode],
    ['mode-options', Boolean(mode)],
    ['os-options', mode === 'os' || mode === 'auto'],
    ['coding-options', mode === 'coding' || mode === 'auto'],
    ['cn-options', cnMode || mode === 'auto'],
    ['project-options', projectMode],
    ['model-options', !cnMode],
    ['key-options', !cnMode],
    ['formatting-shell', !projectMode],
    ['standard-aims-panel', !projectMode],
    ['project-file-panel', projectMode]
  ];
  for (const [id, show] of visibility) byId(id).style.display = show ? 'block' : 'none';
  byId('quality-options').style.display = (cnMode || projectMode) ? 'none' : 'flex';
  byId('fileStyle').value = state.config.customStyle || 'os';
  byId('setupModeSummary').textContent = MODE_LABELS[mode] || 'CHOOSE A MODE ABOVE';
  byId('setupFileSummary').textContent = MODE_SUMMARIES[mode] || 'A clear, consistent format.';
  byId('setupStatusTitle').textContent = projectMode ? 'Context bridge' : 'Ready to go';
  byId('setupStatusText').textContent = projectMode
    ? 'Choose a report type, then collect verified context from the AI session already working on your project.'
    : 'Configure your settings, then proceed to write your experiment aims.';
  byId('setupProceedLabel').textContent = projectMode ? 'Open Context Bridge' : 'Proceed to Aims';
  byId('stepDataLabel').textContent = projectMode ? 'Project Data' : 'Aims';
  byId('stepGenerateLabel').textContent = projectMode ? 'Build Report' : 'Generate';
}

function selectProjectSubmode(submode, preserveContext = false) {
  if (!['frontend', 'dbms'].includes(submode)) return;
  const changed = state.config.projectSubmode && state.config.projectSubmode !== submode;
  if (changed) resetProjectSequences();
  state.config.projectSubmode = submode;
  $$('.project-submode-card[data-project-submode]').forEach((card) => {
    const selected = card.dataset.projectSubmode === submode;
    card.classList.toggle('selected', selected);
    card.setAttribute('aria-checked', String(selected));
  });
  if (changed && !preserveContext) {
    state.projectFile = createEmptyProjectFileState();
    byId('projectContextInput').value = '';
  }
  byId('projectSubmodeBadge').textContent = submode.toUpperCase();
  renderProjectValidation();
  renderProjectImages();
  loadProjectPrompt();
}

function toggleApiKey() {
  const input = byId('apiKey');
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  byId('apiKeyEye').className = show ? 'fas fa-eye-slash' : 'fas fa-eye';
}

function toggleCollapse(id) {
  const el = byId(id);
  const open = el.classList.toggle('open');
  byId('formatting-chevron').style.transform = open ? 'rotate(180deg)' : '';
  $(`[aria-controls="${id}"]`)?.setAttribute('aria-expanded', String(open));
}

function proceedToAims() {
  if (!state.config.mode) return showToast('warn', 'Please select a generation mode.');
  if (state.config.mode === 'cn' && !byId('cnName').value.trim()) {
    return showToast('warn', 'Enter your name to personalise the CN file.');
  }
  if (state.config.mode === 'project' && !state.config.projectSubmode) {
    return showToast('warn', 'Choose Frontend or DBMS project report type.');
  }
  saveToLocalStorage();
  navigate('aims');
}

/* ============================
   PROJECT FILE CONTEXT BRIDGE
   ============================ */
const PROJECT_MAX_IMAGES = 16;
const PROJECT_MAX_IMAGE_BYTES = 1_000_000;
const PROJECT_MAX_TOTAL_IMAGE_BYTES = 2_500_000;
const projectPromptCache = {};
let projectValidationSequence = 0;
let projectGenerationSequence = 0;
let projectImageSequence = 0;
let projectAbortController = null;
let projectPersistTimer = null;

function cancelProjectGeneration() {
  projectGenerationSequence++;
  projectAbortController?.abort();
  projectAbortController = null;
  if (state.projectFile.generationStatus === 'generating') {
    state.projectFile.generationStatus = 'idle';
    state.isGenerating = false;
    byId('genSpinner').style.display = 'none';
  }
}

function resetProjectSequences() {
  cancelProjectGeneration();
  projectValidationSequence++;
  projectImageSequence++;
}

function schedulePersistSession() {
  clearTimeout(projectPersistTimer);
  projectPersistTimer = setTimeout(() => {
    projectPersistTimer = null;
    persistSession();
  }, 400);
}

function renderProjectWorkspace() {
  const projectMode = state.config.mode === 'project';
  byId('standard-aims-panel').style.display = projectMode ? 'none' : 'block';
  byId('project-file-panel').style.display = projectMode ? 'block' : 'none';
  if (!projectMode) return;

  const submode = state.config.projectSubmode;
  byId('projectSubmodeBadge').textContent = (submode || 'SELECT TYPE').toUpperCase();
  const input = byId('projectContextInput');
  if (input.value !== state.projectFile.rawContext) input.value = state.projectFile.rawContext || '';
  if (submode && !state.projectFile.prompt) loadProjectPrompt();
  renderProjectValidation();
  renderProjectImages();
}

async function loadProjectPrompt() {
  const submode = state.config.projectSubmode;
  const promptNode = byId('projectCollectorPrompt');
  if (!submode) {
    promptNode.textContent = 'Choose Frontend or DBMS in Setup to load its collector prompt.';
    return;
  }
  if (projectPromptCache[submode]) {
    state.projectFile.prompt = projectPromptCache[submode];
    promptNode.textContent = state.projectFile.prompt;
    return;
  }
  const requestedSubmode = submode;
  promptNode.textContent = 'Loading collector prompt...';
  try {
    const response = await fetch(`/api/project/prompt/${encodeURIComponent(submode)}`);
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error || 'Collector prompt could not be loaded.');
    if (data.prompt) projectPromptCache[requestedSubmode] = data.prompt;
    if (state.config.projectSubmode !== requestedSubmode) return;
    state.projectFile.prompt = data.prompt || '';
    promptNode.textContent = state.projectFile.prompt;
  } catch (err) {
    if (state.config.projectSubmode !== requestedSubmode) return;
    promptNode.textContent = `Collector prompt unavailable: ${err.message}`;
    showToast('error', 'Could not load the collector prompt.');
  }
}

async function copyProjectPrompt() {
  const prompt = state.projectFile.prompt || byId('projectCollectorPrompt').textContent;
  if (!prompt || prompt.startsWith('Loading') || prompt.startsWith('Collector prompt unavailable')) {
    return showToast('warn', 'Wait for the collector prompt to load.');
  }
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(prompt);
    } else {
      const textarea = document.createElement('textarea');
      textarea.value = prompt;
      textarea.setAttribute('readonly', '');
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      if (!document.execCommand?.('copy')) throw new Error('Clipboard access is unavailable.');
      textarea.remove();
    }
    showToast('success', 'Collector prompt copied.');
  } catch {
    showToast('error', 'Clipboard access failed. Select the prompt text and copy it manually.');
  }
}

function markProjectContextStale(rawValue, deferPersist = false) {
  resetProjectSequences();
  state.projectFile.rawContext = String(rawValue ?? byId('projectContextInput').value);
  state.projectFile.normalized = null;
  state.projectFile.report = null;
  state.projectFile.completedSections = {};
  state.projectFile.sectionParts = {};
  state.projectFile.images = [];
  state.projectFile.generationStatus = 'idle';
  state.projectFile.validation = createIdleValidation();
  state.generationComplete = false;
  renderProjectValidation();
  renderProjectImages();
  if (deferPersist) schedulePersistSession();
  else persistSession();
}

function handleProjectContextFile(event) {
  const file = event.target.files?.[0];
  event.target.value = '';
  if (!file) return;
  if (file.size > 1_200_000) {
    return showToast('error', 'Context file is too large. Request compact facts only (maximum 300,000 characters).');
  }
  if (!file.name.toLowerCase().endsWith('.json')) return showToast('error', 'Choose a .json context file.');
  const reader = new FileReader();
  reader.onload = () => {
    const value = String(reader.result || '');
    byId('projectContextInput').value = value;
    markProjectContextStale(value);
    showToast('success', `Imported ${file.name}`);
  };
  reader.onerror = () => showToast('error', 'The context file could not be read.');
  reader.readAsText(file);
}

function renderProjectValidation() {
  const size = (state.projectFile.rawContext || '').length;
  byId('projectContextSize').textContent = `${size.toLocaleString()} characters · limit 300,000`;
  const panel = byId('projectValidationPanel');
  const summary = byId('projectValidationSummary');
  const details = byId('projectValidationDetails');
  const button = byId('projectGenerateBtn');
  if (!panel || !summary || !details || !button) return;

  const validation = state.projectFile.validation;
  const notValid = validation.status !== 'valid';
  panel.className = 'project-validation';
  byId('validateProjectBtn').disabled = validation.status === 'validating';
  for (const id of ['projectGenerateBtn', 'projectImageInput', 'projectImageButton', 'projectExportImageButton']) {
    byId(id).disabled = notValid;
  }
  if (validation.status === 'validating') {
    summary.textContent = 'Validating the context schema and project evidence...';
    details.innerHTML = '';
    return;
  }
  if (validation.status === 'idle') {
    summary.textContent = state.projectFile.rawContext ? 'Context changed. Run validation again.' : 'Validation has not run yet.';
    details.innerHTML = '';
    return;
  }

  const errors = [...(validation.errors || []), ...(validation.missingFields || []).map(path => `Missing: ${path}`)];
  const warnings = validation.warnings || [];
  panel.classList.add(validation.status === 'valid' ? 'valid' : 'invalid');
  summary.innerHTML = validation.status === 'valid'
    ? '<span class="validation-ok"><i aria-hidden="true" class="fas fa-circle-check"></i> Context is valid and ready.</span>'
    : '<span class="validation-error"><i aria-hidden="true" class="fas fa-circle-xmark"></i> Context needs attention.</span>';
  details.innerHTML = [
    errors.length ? `<ul class="validation-error">${errors.map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ul>` : '',
    warnings.length ? `<ul class="validation-warning">${warnings.map(item => `<li>${escapeHtml(item)}</li>`).join('')}</ul>` : '',
    validation.generationNeeded?.length
      ? `<p class="helper">PractiGen will complete: ${escapeHtml(validation.generationNeeded.join(', '))}</p>`
      : '<p class="helper">All report prose was supplied; no fallback LLM call is required.</p>'
  ].join('');
}

async function validateProjectContext() {
  const submode = state.config.projectSubmode;
  const rawContext = byId('projectContextInput').value.trim();
  if (!submode) return showToast('warn', 'Choose Frontend or DBMS first.');
  if (!rawContext) return showToast('warn', 'Paste the JSON returned by your existing AI session.');
  if (rawContext.length > 300_000) {
    return showToast('error', 'Context exceeds 300,000 characters. Request compact facts without report prose.');
  }
  if (rawContext !== state.projectFile.rawContext.trim()) markProjectContextStale(rawContext);

  state.projectFile.rawContext = rawContext;
  const requestSequence = ++projectValidationSequence;
  const requestedSubmode = submode;
  state.projectFile.validation = createIdleValidation('validating');
  renderProjectValidation();
  const validateButton = byId('validateProjectBtn');
  validateButton.disabled = true;
  try {
    const response = await postJson('/api/project/validate', { submode, context: rawContext });
    const data = await response.json().catch(() => ({}));
    if (requestSequence !== projectValidationSequence
        || state.config.projectSubmode !== requestedSubmode
        || byId('projectContextInput').value.trim() !== rawContext) return;
    if (!response.ok) throw new Error(data.error || 'Context validation failed.');
    state.projectFile.normalized = data.valid ? data.normalized : null;
    state.projectFile.report = null;
    state.projectFile.validation = {
      status: data.valid ? 'valid' : 'invalid',
      errors: data.errors || [],
      missingFields: data.missing_fields || [],
      warnings: data.warnings || [],
      generationNeeded: data.generation_needed || []
    };
    renderProjectValidation();
    if (data.valid) {
      persistSession();
      showToast('success', 'Project context validated.');
    } else {
      showToast('warn', 'The context pack is incomplete.');
    }
  } catch (err) {
    if (requestSequence !== projectValidationSequence) return;
    state.projectFile.normalized = null;
    state.projectFile.validation = createIdleValidation('invalid', [err.message]);
    renderProjectValidation();
    showToast('error', 'Context validation failed.');
  } finally {
    if (requestSequence === projectValidationSequence) validateButton.disabled = false;
  }
}

function baseImageName(filename) {
  return String(filename || '').replace(/\\/g, '/').split('/').pop();
}

function normalizeImageName(filename) {
  return baseImageName(filename).toLowerCase();
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  });
}

function loadBrowserImage(dataUrl) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('Image decoding failed.'));
    image.src = dataUrl;
  });
}

async function encodeCanvasJpeg(source, width, height, qualities, targetBytes) {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  let blob = null;
  for (const quality of qualities) {
    blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
    if (blob && blob.size <= targetBytes) break;
  }
  return { canvas, blob };
}

async function prepareProjectImage(file) {
  if (!['image/png', 'image/jpeg'].includes(file.type)) {
    throw new Error(`${file.name} is not a PNG or JPEG image.`);
  }
  if (file.size > 8_000_000) throw new Error(`${file.name} exceeds the 8 MB input limit.`);

  let dataUrl = await readFileAsDataUrl(file);
  let mediaType = file.type;
  let bytes = file.size;
  const image = await loadBrowserImage(dataUrl);
  const declaredCount = Math.max(getDeclaredProjectImages().size, 1);
  const targetBytes = Math.min(PROJECT_MAX_IMAGE_BYTES, Math.floor(PROJECT_MAX_TOTAL_IMAGE_BYTES / declaredCount));

  if (file.size > targetBytes || image.width > 1600 || image.height > 1200) {
    const scale = Math.min(1600 / image.width, 1200 / image.height, 1);
    let { canvas, blob } = await encodeCanvasJpeg(image, image.width * scale, image.height * scale, [0.82, 0.7, 0.58], targetBytes);
    if (blob && blob.size > targetBytes) {
      const shrink = Math.min(Math.sqrt(targetBytes / blob.size) * 0.9, 0.9);
      ({ blob } = await encodeCanvasJpeg(canvas, canvas.width * shrink, canvas.height * shrink, [0.7], targetBytes));
    }
    if (!blob) throw new Error(`${file.name} could not be optimized.`);
    dataUrl = await readFileAsDataUrl(blob);
    mediaType = 'image/jpeg';
    bytes = blob.size;
  }
  if (bytes > targetBytes) {
    throw new Error(`${file.name} remains larger than its ${Math.round(targetBytes / 1024)} KB report budget after optimization.`);
  }

  const metadata = getProjectImageMetadata(file.name);
  if (!metadata) throw new Error(`${file.name} is not declared in the validated context pack.`);
  return {
    filename: file.name,
    media_type: mediaType,
    data_base64: dataUrl.split(',', 2)[1] || '',
    bytes,
    caption: metadata.caption || file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '),
    section: metadata.section || 'results',
    use_case_id: metadata.use_case_id || ''
  };
}

function getProjectImageMetadata(filename) {
  const normalized = state.projectFile.normalized || state.projectFile.report?.context;
  if (!normalized) return null;
  const cleanName = normalizeImageName(filename);
  const declared = (normalized.figures || []).find(item => normalizeImageName(item.filename) === cleanName);
  if (declared) return declared;
  const result = (normalized.project?.results || []).find(item => normalizeImageName(item.screenshot_filename) === cleanName);
  if (result) return { caption: result.title, section: 'results', use_case_id: result.id };
  const useCase = (normalized.dbms?.use_cases || []).find(item => normalizeImageName(item.screenshot_filename) === cleanName);
  return useCase ? { caption: useCase.title, section: 'use_case', use_case_id: useCase.id } : null;
}

async function handleProjectImages(event) {
  const files = Array.from(event.target.files || []);
  event.target.value = '';
  if (!files.length) return;
  const requestSequence = ++projectImageSequence;
  const contextAtStart = state.projectFile.normalized;
  if (state.projectFile.images.length + files.length > PROJECT_MAX_IMAGES) {
    return showToast('warn', `A report can contain at most ${PROJECT_MAX_IMAGES} uploaded images.`);
  }

  for (const file of files) {
    if (state.projectFile.images.some(image => normalizeImageName(image.filename) === normalizeImageName(file.name))) {
      showToast('warn', `${file.name} is already selected.`);
      continue;
    }
    try {
      const prepared = await prepareProjectImage(file);
      if (requestSequence !== projectImageSequence || state.projectFile.normalized !== contextAtStart) return;
      const currentBytes = state.projectFile.images.reduce((sum, image) => sum + image.bytes, 0);
      if (currentBytes + prepared.bytes > PROJECT_MAX_TOTAL_IMAGE_BYTES) {
        throw new Error('Combined images would exceed the 2.5 MB export limit.');
      }
      state.projectFile.images.push(prepared);
    } catch (err) {
      if (requestSequence !== projectImageSequence) return;
      showToast('error', err.message);
    }
  }
  if (requestSequence !== projectImageSequence) return;
  renderProjectImages();
}

function removeProjectImage(index) {
  projectImageSequence++;
  state.projectFile.images.splice(index, 1);
  renderProjectImages();
}

function isProjectErdSection(section) {
  return ['erd', 'e-r diagram'].includes(String(section || '').trim().toLowerCase());
}

function getDeclaredProjectImages(requiredOnly = false) {
  const normalized = state.projectFile.normalized || state.projectFile.report?.context;
  const declarations = new Map();
  const add = (filename) => {
    const value = baseImageName(filename);
    if (value) declarations.set(value.toLowerCase(), value);
  };
  if (!normalized) return declarations;
  (normalized.figures || []).forEach(figure => {
    if (!(requiredOnly && normalized.submode === 'dbms' && isProjectErdSection(figure.section))) add(figure.filename);
  });
  const items = normalized.submode === 'frontend' ? normalized.project?.results : normalized.dbms?.use_cases;
  (items || []).forEach(item => add(item.screenshot_filename));
  return declarations;
}

function getMissingProjectImages() {
  const uploaded = new Set(state.projectFile.images.map(image => normalizeImageName(image.filename)));
  return [...getDeclaredProjectImages(true).entries()]
    .filter(([key]) => !uploaded.has(key))
    .map(([, filename]) => filename);
}

function renderProjectExportImageStatus() {
  const status = byId('projectExportImageStatus');
  if (!status) return;
  const declared = getDeclaredProjectImages(true);
  const missing = getMissingProjectImages();
  const uploadedCount = declared.size - missing.length;
  status.textContent = missing.length
    ? `${uploadedCount} of ${declared.size} uploaded. Missing: ${missing.join(', ')}`
    : `${uploadedCount} of ${declared.size} required images uploaded.`;
  if (state.config.projectSubmode === 'dbms') {
    status.textContent += getUploadedProjectErds().length
      ? ' Your uploaded E-R diagram will be used.'
      : ' The E-R diagram is included automatically.';
  }
  byId('projectExportImageButton').disabled = state.projectFile.validation.status !== 'valid';
  if (state.config.mode === 'project') byId('downloadBtn').disabled = missing.length > 0;
}

function renderProjectImages() {
  const containers = [byId('projectImageList'), byId('projectExportImageList')].filter(Boolean);
  const content = state.projectFile.images.length ? state.projectFile.images.map((image, index) => `
    <span class="project-image-chip" title="${escapeHtml(image.caption)}">
      <i aria-hidden="true" class="fas fa-image" style="color:var(--accent)"></i>
      <span>${escapeHtml(image.filename)} (${Math.round(image.bytes / 1024)} KB)</span>
      <button type="button" onclick="removeProjectImage(${index})" aria-label="Remove image"><i aria-hidden="true" class="fas fa-xmark"></i></button>
    </span>`).join('') : '<span class="helper">No images selected.</span>';
  containers.forEach(container => { container.innerHTML = content; });
  renderProjectExportImageStatus();
  if (state.config.mode === 'project' && state.projectFile.report?.submode === 'dbms') renderProjectReview();
}

/* ============================
   AIMS EDITOR
   ============================ */
const aimsEditor = byId('aimsEditor');
const lineNumbers = byId('lineNumbers');
const editorHighlight = byId('editorHighlight');
const editorBody = byId('editorBody');
const HTML_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
let lastLineCount = 0;

function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, ch => HTML_ESCAPES[ch]);
}

function updateEditorDisplay() {
  const text = aimsEditor.value;
  state.aimsText = text;
  const lines = text.split('\n');
  editorHighlight.innerHTML = lines.map(line =>
    line.trim() === '---' ? `<span class="sep-line">${escapeHtml(line)}</span>` : escapeHtml(line)
  ).join('\n') + '\n';

  const count = Math.max(lines.length, 1);
  if (count !== lastLineCount) {
    lastLineCount = count;
    lineNumbers.textContent = Array.from({ length: count }, (_, i) => i + 1).join('\n');
  }

  const aims = parseAims(text);
  const badge = byId('aimCountBadge');
  badge.textContent = `${aims.length} experiment${aims.length !== 1 ? 's' : ''} detected`;
  badge.className = `badge ${aims.length > 0 ? 'badge-accent' : 'badge-muted'}`;
  byId('startGenBtn').disabled = aims.length === 0;
}

function parseAims(text) {
  if (state.config.mode === 'cn' && !text.includes('---')) {
    const numbered = text.split(/(?:^|\n)\s*(?:(?:Experiment|Exp\.?)\s*(?:No\.?\s*)?)?\d+[.)\-:]\s*/i).map(s => s.trim()).filter(Boolean);
    if (numbered.length > 1) return numbered;
    return text.split('\n').map(s => s.trim()).filter(Boolean);
  }
  return text.split('---').map(s => s.trim()).filter(Boolean);
}

function readTextFileToEditor(file) {
  const reader = new FileReader();
  reader.onload = (ev) => {
    aimsEditor.value = ev.target.result;
    updateEditorDisplay();
    showToast('success', `Imported ${file.name}`);
  };
  reader.readAsText(file);
}

if (aimsEditor) {
  aimsEditor.addEventListener('scroll', () => { lineNumbers.scrollTop = aimsEditor.scrollTop; });
  aimsEditor.addEventListener('input', updateEditorDisplay);
}
if (editorBody) {
  editorBody.addEventListener('scroll', () => {
    editorHighlight.style.transform = `translateY(${-editorBody.scrollTop}px)`;
    lineNumbers.style.transform = `translateY(${-editorBody.scrollTop}px)`;
  });
}

const editorWindow = byId('editorWindow');
if (editorWindow) {
  editorWindow.addEventListener('dragover', (e) => { e.preventDefault(); editorWindow.classList.add('drop-zone-active'); });
  editorWindow.addEventListener('dragleave', () => editorWindow.classList.remove('drop-zone-active'));
  editorWindow.addEventListener('drop', (e) => {
    e.preventDefault();
    editorWindow.classList.remove('drop-zone-active');
    const file = e.dataTransfer.files[0];
    if (file && file.name.endsWith('.txt')) readTextFileToEditor(file);
    else showToast('error', 'Please drop a .txt file.');
  });
}

function importFile() { byId('fileInput').click(); }
function handleFileImport(e) {
  const file = e.target.files[0];
  e.target.value = '';
  if (file) readTextFileToEditor(file);
}

async function loadSamples() {
  if (state.config.mode === 'cn') {
    try {
      const res = await fetch('/api/cn/catalog');
      if (!res.ok) throw new Error('Could not load CN sample aims.');
      const data = await res.json();
      aimsEditor.value = data.experiments.map(e => e.aim).join('\n---\n');
      updateEditorDisplay();
      showToast('success', 'Eight CN sample aims loaded');
    } catch (err) { showToast('error', err.message); }
    return;
  }
  aimsEditor.value = sampleAims;
  updateEditorDisplay();
  showToast('success', 'Sample aims loaded — 6 experiments detected');
}

/* ============================
   GENERATION
   ============================ */
function setGenProgress(pct, countText) {
  byId('genProgress').style.width = `${pct}%`;
  byId('genPercent').textContent = `${pct}%`;
  byId('generationProgressTrack').setAttribute('aria-valuenow', String(pct));
  if (countText !== undefined) byId('genCount').textContent = countText;
}

function genContext() {
  const baseUrl = byId('apiEndpoint').value.trim();
  const model = byId('customModel').value.trim();
  const apiKey = byId('apiKey').value.trim();
  Object.assign(state.config, { baseUrl, model, apiKey });
  return { provider: baseUrl ? 'custom' : 'groq', model, apiKey, baseUrl };
}

function buildGeneratePayload(aim, seed = Math.random().toString(36).substring(2, 8), ctx = genContext()) {
  const autoDetect = state.config.mode === 'auto';
  return {
    aim,
    base_url: ctx.baseUrl,
    api_key: ctx.apiKey,
    provider: ctx.provider,
    model: ctx.model,
    mode: autoDetect ? 'auto' : state.config.mode,
    auto_detect: autoDetect,
    code_language: state.config.codeLang,
    student: state.config.student || {},
    terminal_user: state.config.termUser,
    terminal_host: state.config.termHost,
    variation_seed: seed,
    jev_quality_gate: state.config.jevQualityGate
  };
}

function applyExperimentData(exp, data) {
  exp.theory = data.concept || 'No concept description provided.';
  exp.code = data.code || '// No code provided.';
  exp.output = data.output || 'No output.';
  exp.caption = data.caption || 'Experiment Output';
  exp.steps = data.steps || [];
  exp.cn = data.mode === 'cn' ? data : null;
  if (data.code_language) exp.codeLanguage = data.code_language;
  if (data.mode) exp.detectedMode = data.mode;
  exp.qualityGate = data.quality_gate || null;
  exp.status = 'complete';
  return exp;
}

async function startGeneration() {
  if (state.config.mode === 'project') return startProjectGeneration();
  const aims = parseAims(state.aimsText);
  if (aims.length === 0) return;

  byId('generationTitle').innerHTML = 'AI Generation <div class="spinner" id="genSpinner"></div>';
  byId('generationBackLabel').textContent = 'Modify Aims';

  state.config.termUser = byId('termUser')?.value || 'student';
  state.config.termHost = byId('termHost')?.value || 'ubuntu';
  state.config.student = { name: $('#cnName').value.trim(), roll: $('#cnRoll').value.trim(), section: $('#cnSection').value.trim() };
  state.config.codeLang = byId('codeLang')?.value || 'c';
  state.config.jevQualityGate = Boolean(byId('jevQualityGate')?.checked);

  const { model } = genContext();
  state.experiments = aims.map((aim, i) => ({
    id: i, aim, status: 'queued', number: String(i + 1).padStart(3, '0'),
    theory: '', code: '', output: '', caption: '', steps: []
  }));
  state.isGenerating = true;
  state.generationComplete = false;

  byId('genTerminal').innerHTML = '';
  byId('reviewBtn').style.display = 'none';
  byId('genSpinner').style.display = 'block';
  byId('genSubtitle').textContent = state.config.mode === 'cn'
    ? 'Preparing personalised CN experiments...'
    : `Processing your experiments with ${model || 'the configured model'}...`;

  navigate('generation');
  renderExpGrid();

  const batchSize = state.config.mode === 'cn' ? 3 : 1;
  const generationExperiments = state.experiments;
  addGenLog(`Starting generation for ${aims.length} experiment(s)`, 'info');
  addGenLog(state.config.mode === 'cn' ? 'CN templates: addressing, configurations and figures' : `Model: ${model || 'server default'}`, 'info');
  addGenLog(`Concurrency: ${batchSize} experiment(s) at a time`, 'info');
  addGenLog('---', 'info');

  for (let i = 0; i < generationExperiments.length; i += batchSize) {
    if (!state.isGenerating || state.experiments !== generationExperiments) return;
    await Promise.all(generationExperiments.slice(i, i + batchSize).map((exp) => generateOne(exp.id)));
  }
  if (state.isGenerating && state.experiments === generationExperiments) finishGeneration();
}

function renderProjectGenerationCard(status, message) {
  const statusClass = status === 'complete' ? 'complete' : status === 'failed' ? 'failed' : 'synthesizing';
  const icon = status === 'complete' ? 'fa-circle-check' : status === 'failed' ? 'fa-circle-xmark' : 'fa-spinner fa-spin';
  const label = status === 'complete' ? 'REPORT READY' : status === 'failed' ? 'BUILD FAILED' : 'ASSEMBLING REPORT';
  const title = state.projectFile.normalized?.project?.title || 'Project report';
  byId('expGrid').innerHTML = `
    <div class="exp-card project-generation-card ${statusClass}">
      <span class="project-gen-kicker"><i aria-hidden="true" class="fas ${icon}"></i> ${label}</span>
      <h3>${escapeHtml(title)}</h3>
      <p>${escapeHtml(message || '')}</p>
    </div>`;
}

async function startProjectGeneration() {
  if (state.isGenerating) return;
  if (state.projectFile.validation.status !== 'valid' || !state.projectFile.normalized) {
    return showToast('warn', 'Validate the project context before building the report.');
  }
  const { provider, model, apiKey, baseUrl } = genContext();
  const requestSequence = ++projectGenerationSequence;
  projectAbortController = typeof AbortController === 'undefined' ? null : new AbortController();
  const signal = projectAbortController?.signal;
  const generatedFields = state.projectFile.validation.generationNeeded || [];
  state.projectFile.sectionParts ||= {};
  state.isGenerating = true;
  state.generationComplete = false;
  state.projectFile.generationStatus = 'generating';

  byId('generationTitle').innerHTML = 'Project Report Build <div class="spinner" id="genSpinner"></div>';
  byId('generationBackLabel').textContent = 'Modify Context';
  byId('genTerminal').innerHTML = '';
  byId('reviewBtn').style.display = 'none';
  byId('genSpinner').style.display = 'block';
  byId('genSubtitle').textContent = generatedFields.length
    ? `Completing ${generatedFields.length} missing section(s), then assembling the report...`
    : 'All prose supplied. Assembling the validated report...';
  setGenProgress(15, '0 of 1');
  navigate('generation');
  renderProjectGenerationCard('generating', 'Validating facts and applying the selected report convention.');
  addGenLog(`Project type: ${state.config.projectSubmode.toUpperCase()}`, 'info');
  addGenLog('Verified context accepted', 'success');
  if (generatedFields.length) {
    addGenLog(`Hybrid completion: ${generatedFields.join(', ')}`, 'info');
    addGenLog(`Model: ${model || 'server default'}`, 'info');
  } else {
    addGenLog('No fallback LLM call required', 'success');
  }

  try {
    for (let index = 0; index < generatedFields.length; index++) {
      const section = generatedFields[index];
      if (state.projectFile.completedSections[section]) continue;
      const label = section.replaceAll('_', ' ');
      const parts = state.projectFile.sectionParts[section] ||= [];
      while (!state.projectFile.completedSections[section]) {
        const partIndex = parts.length;
        renderProjectGenerationCard('generating', `Writing ${label}, part ${partIndex + 1} (${index + 1}/${generatedFields.length} sections)...`);
        const sectionResponse = await postJson('/api/project/section', {
          submode: state.config.projectSubmode, context: state.projectFile.normalized,
          section, part_index: partIndex, previous_parts: parts,
          provider, model, base_url: baseUrl, api_key: apiKey
        }, signal);
        const sectionData = await sectionResponse.json().catch(() => ({}));
        if (requestSequence !== projectGenerationSequence || !state.isGenerating) return;
        if (!sectionResponse.ok || sectionData.error || typeof sectionData.text !== 'string' || !sectionData.text.trim()) {
          const reference = sectionData.request_id ? ` Reference: ${sectionData.request_id}.` : '';
          throw new Error(`${label}, part ${partIndex + 1}: ${sectionData.error || 'No section returned. The server may have timed out.'}${reference} Completed sections and parts are saved; retry to continue.`);
        }
        const partCount = sectionData.part_count ?? 1;
        if (!Number.isInteger(partCount) || partCount <= partIndex || partCount > 12
            || (sectionData.part_index !== undefined && sectionData.part_index !== partIndex)) {
          throw new Error(`${label}: Invalid section progress returned. Saved work has been preserved.`);
        }
        parts.push(sectionData.text);
        if (parts.length === partCount) state.projectFile.completedSections[section] = parts.join('\n\n');
        persistSession();
        addGenLog(`Saved ${label}, part ${parts.length}/${partCount}`, 'success');
      }
      setGenProgress(Math.round(10 + 80 * (index + 1) / generatedFields.length));
      addGenLog(`Saved ${label}`, 'success');
    }

    const response = await postJson('/api/project/generate', {
      submode: state.config.projectSubmode,
      context: state.projectFile.normalized,
      completed_sections: state.projectFile.completedSections,
      provider: provider || 'groq', model, base_url: baseUrl, api_key: apiKey
    }, signal);
    const data = await response.json().catch(() => ({}));
    if (requestSequence !== projectGenerationSequence) return;
    if (!response.ok || data.error) throw new Error(data.error || 'Project report generation failed.');
    if (!state.isGenerating) return;

    state.projectFile.report = data.report;
    state.projectFile.generationStatus = 'complete';
    state.generationComplete = true;
    setGenProgress(100, '1 of 1');
    byId('genSubtitle').textContent = 'Project report assembled successfully.';
    renderProjectGenerationCard('complete', 'The structured report is ready for review and Word export.');
    addGenLog('Report sections assembled', 'success');
    for (const warning of data.warnings || []) addGenLog(warning, 'warn');
    addGenLog('Project report ready for review', 'success');
    const reviewButton = byId('reviewBtn');
    reviewButton.style.display = 'inline-flex';
    reviewButton.style.animation = 'fadeSlideIn 0.4s ease';
    persistSession();
  } catch (err) {
    if (requestSequence !== projectGenerationSequence || !state.isGenerating) return;
    state.projectFile.generationStatus = 'failed';
    renderProjectGenerationCard('failed', err.message);
    byId('expGrid').insertAdjacentHTML('beforeend', '<button class="btn btn-primary" onclick="startProjectGeneration()">Retry remaining sections</button>');
    byId('genSubtitle').textContent = 'The report could not be assembled.';
    addGenLog(`Project report failed: ${err.message}`, 'error');
    showToast('error', 'Project report generation failed.');
  } finally {
    if (requestSequence === projectGenerationSequence) {
      state.isGenerating = false;
      projectAbortController = null;
      byId('genSpinner').style.display = 'none';
    }
  }
}

async function readGenerationResponse(response) {
  const data = await response.json().catch(() => null);
  const valid = data && typeof data === 'object' && !Array.isArray(data);
  const usable = valid && (data.mode === 'cn' || (typeof data.concept === 'string' && data.concept.trim()));
  if (!response.ok || !usable || data.error) {
    const reference = data?.request_id ? ` Reference: ${data.request_id}.` : '';
    const error = new Error((data?.error || `Server returned HTTP ${response.status}; no usable response received.`) + reference);
    error.retryable = data?.retryable !== false && data?.auto_retry !== false
      && ((response.ok && !usable) || response.status >= 500 || [408, 429].includes(response.status));
    throw error;
  }
  return data;
}

async function generateOne(idx) {
  const exp = state.experiments[idx];
  if (!exp || !state.isGenerating) return;
  const generationExperiments = state.experiments;
  const isActive = () => state.isGenerating && state.experiments === generationExperiments;
  const ctx = genContext();

  exp.status = 'synthesizing';
  renderExpGrid();
  addGenLog(`Generating experiment ${idx + 1}/${state.experiments.length}...`, 'info');

  let success = false;
  let attempts = 0;
  const maxAttempts = 3;

  while (attempts < maxAttempts && !success && isActive()) {
    attempts++;
    if (attempts > 1) {
      const delayMs = 2000 * 2 ** (attempts - 2);
      addGenLog(`Waiting ${delayMs / 1000}s before retrying experiment ${idx + 1} (attempt ${attempts}/${maxAttempts})...`, 'warn');
      await new Promise(resolve => setTimeout(resolve, delayMs));
      if (!isActive()) return;
    }

    const started = Date.now();
    try {
      const response = await postJson('/api/generate', buildGeneratePayload(exp.aim, undefined, ctx));
      const data = await readGenerationResponse(response);
      if (!isActive()) return;

      applyExperimentData(exp, data);
      success = true;
      addGenLog(`Experiment ${idx + 1} complete`, 'success');
      if (data.quality_gate?.status === 'complete') {
        addGenLog(`Jev quality gate: ${data.quality_gate.answers?.decision?.choice || 'review complete'}`, 'info');
      }
      persistSession();
    } catch (err) {
      if (!isActive()) return;
      addGenLog(`Experiment ${idx + 1} attempt ${attempts} failed after ${((Date.now() - started) / 1000).toFixed(1)}s: ${err.message}`, 'error');
      if (attempts >= maxAttempts || err.retryable === false) {
        exp.status = 'failed';
        attempts = maxAttempts;
      }
    }
    renderExpGrid();
    updateGenProgress();
  }
}

function finishGeneration() {
  state.isGenerating = false;
  state.generationComplete = true;
  byId('genSpinner').style.display = 'none';
  byId('genSubtitle').textContent = 'All experiments processed.';

  const failed = state.experiments.filter(e => e.status === 'failed').length;
  const complete = state.experiments.filter(e => e.status === 'complete').length;
  persistSession();
  addGenLog('---', 'info');
  addGenLog(`Generation complete: ${complete} succeeded, ${failed} failed`, failed > 0 ? 'warn' : 'success');

  if (complete > 0) {
    const btn = byId('reviewBtn');
    btn.style.display = 'inline-flex';
    btn.style.animation = 'fadeSlideIn 0.4s ease';
  }
}

function stopGeneration() {
  cancelProjectGeneration();
  state.isGenerating = false;
  byId('genSpinner').style.display = 'none';
  navigate('aims');
}

async function retryExperiment(idx) {
  if (idx < 0 || idx >= state.experiments.length) return;
  const exp = state.experiments[idx];
  exp.status = 'synthesizing';
  renderExpGrid();
  addGenLog(`Retrying experiment ${idx + 1}...`, 'warn');

  try {
    const response = await postJson('/api/generate', buildGeneratePayload(exp.aim));
    const data = await readGenerationResponse(response);
    applyExperimentData(exp, data);
    persistSession();
    addGenLog(`Experiment ${idx + 1} retry complete`, 'success');
  } catch (err) {
    exp.status = 'failed';
    addGenLog(`Experiment ${idx + 1} retry failed: ${err.message}`, 'error');
  }

  renderExpGrid();
  updateGenProgress();
  if (state.currentView === 'review') renderReview();
}

const EXP_STATUS_META = {
  queued:       { icon: 'fa-clock',             color: 'var(--muted)',   label: 'QUEUED',     bg: 'var(--hover)' },
  synthesizing: { icon: 'fa-spinner fa-spin',   color: 'var(--accent)',  label: 'GENERATING', bg: 'var(--accent-dim)' },
  complete:     { icon: 'fa-circle-check',      color: 'var(--success)', label: 'COMPLETE',   bg: 'rgba(34,197,94,0.1)' },
  failed:       { icon: 'fa-circle-xmark',      color: 'var(--error)',   label: 'FAILED',     bg: 'var(--error-dim)' }
};

function renderExpGrid() {
  byId('expGrid').innerHTML = state.experiments.map((exp, i) => {
    const m = EXP_STATUS_META[exp.status] || EXP_STATUS_META.queued;
    return `
      <div class="exp-card ${exp.status}">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.5rem;">
          <span style="font-size:0.72rem;font-family:'JetBrains Mono',monospace;color:var(--muted);">EXP-${exp.number}</span>
          <i aria-hidden="true" class="fas ${m.icon}" style="color:${m.color};font-size:0.85rem;"></i>
        </div>
        <p style="font-size:0.85rem;font-weight:600;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:0.3rem;">${escapeHtml(exp.aim)}</p>
        <div style="margin-top:0.6rem;">
          <span class="badge" style="background:${m.bg};color:${m.color};font-size:0.65rem;">${m.label}</span>
          ${exp.status === 'failed' ? `<button class="btn btn-danger" style="margin-left:0.5rem;padding:0.2rem 0.6rem;font-size:0.72rem;" onclick="retryExperiment(${i})">RETRY</button>` : ''}
        </div>
      </div>`;
  }).join('');
}

function updateGenProgress() {
  const total = state.experiments.length;
  const done = state.experiments.filter(e => e.status === 'complete' || e.status === 'failed').length;
  setGenProgress(Math.round((done / total) * 100), `${done} of ${total}`);
}

const LOG_PREFIXES = { success: '✔', error: '✖', warn: '⚠' };
function createLogLine(message, type) {
  const line = document.createElement('div');
  if (message === '---') {
    line.className = 'log-line';
    line.textContent = '─────────────────────────';
  } else {
    line.className = `log-line log-${type}`;
    line.textContent = `${LOG_PREFIXES[type] || '➜'}  ${message}`;
  }
  return line;
}

function appendTerminalLog(terminalId, message, type) {
  const terminal = byId(terminalId);
  if (!terminal) return;
  terminal.appendChild(createLogLine(message, type));
  scrollTerminalToBottom(terminalId);
}

function renderTerminalLogs(terminalId, entries) {
  const terminal = byId(terminalId);
  if (!terminal) return;
  terminal.innerHTML = '';
  const target = document.createDocumentFragment ? document.createDocumentFragment() : terminal;
  entries.forEach(([message, type]) => target.appendChild(createLogLine(message, type)));
  if (target !== terminal) terminal.appendChild(target);
  scrollTerminalToBottom(terminalId);
}

function addGenLog(message, type) { appendTerminalLog('genTerminal', message, type); }
function addExportLog(message, type) { appendTerminalLog('exportTerminal', message, type); }

function scrollTerminalToBottom(id) {
  const el = byId(id);
  if (el) requestAnimationFrame(() => { el.scrollTop = el.scrollHeight; });
}

/* ============================
   REVIEW
   ============================ */
function renderCnReview(exp, index) {
  const cn = exp.cn;
  const figures = cn.figures.map(fig => {
    const source = /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(fig.data_url || '') ? fig.data_url : '';
    return `<figure class="cn-figure"><img src="${source}" alt="${escapeHtml(fig.caption)}" loading="lazy"><figcaption>${escapeHtml(fig.caption)}</figcaption></figure>`;
  }).join('');
  const configurations = cn.configurations.map(c =>
    `<details><summary>${escapeHtml(c.device)} configuration</summary><pre class="code-block">${escapeHtml(c.commands.join('\n'))}</pre></details>`
  ).join('');
  return `<div class="cn-review">
    <p class="helper">${escapeHtml([cn.profile.name, cn.profile.roll, cn.profile.section].filter(Boolean).join(' | '))}</p>
    <h4>Requirements</h4><ul>${cn.requirements.map(r => `<li>${escapeHtml(r)}</li>`).join('')}</ul>
    <h4>Procedure / Commands</h4><ol>${cn.procedure.map(s => `<li>${escapeHtml(s)}</li>`).join('')}</ol>
    ${configurations}<div class="cn-figures">${figures}</div>
    <p>${escapeHtml(cn.result)}</p>
    <button class="btn btn-secondary" onclick="downloadCnPlan(${index})">Download network plan</button>
  </div>`;
}

function downloadCnPlan(index) {
  const exp = state.experiments[index];
  const plan = { ...exp.cn, figures: exp.cn.figures.map(({ data_url, ...figure }) => figure) };
  triggerBlobDownload(new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' }), `CN_Experiment_${index + 1}_Plan.json`);
}

function projectReportWithoutPreviews(report) {
  if (!report) return report;
  const { erd_diagrams, ...rest } = report;
  return rest;
}

function getUploadedProjectErds() {
  return state.projectFile.images.filter(image => isProjectErdSection(getProjectImageMetadata(image.filename)?.section));
}

let projectPreviewRequest = { report: null, status: 'idle', error: '' };

async function refreshProjectDiagrams() {
  const report = state.projectFile.report;
  if (!report || report.submode !== 'dbms') return;
  if (projectPreviewRequest.report === report && projectPreviewRequest.status === 'loading') return;
  projectPreviewRequest = { report, status: 'loading', error: '' };
  if (state.config.mode === 'project') renderProjectReview();
  try {
    const response = await postJson('/api/project/preview', { report: projectReportWithoutPreviews(report) });
    const data = await response.json().catch(() => ({}));
    if (state.projectFile.report !== report) return;
    if (!response.ok || data.error) throw new Error(data.error || `Could not load the diagram (HTTP ${response.status}).`);
    if (!Array.isArray(data.report?.erd_diagrams) || !data.report.erd_diagrams.length) {
      throw new Error('The diagram preview was empty. Try loading it again.');
    }
    state.projectFile.report = data.report;
    projectPreviewRequest = { report: data.report, status: 'ready', error: '' };
    persistSession();
  } catch (err) {
    if (state.projectFile.report !== report) return;
    projectPreviewRequest = { report, status: 'failed', error: err.message };
  }
  if (state.config.mode === 'project' && (state.projectFile.report === report || state.projectFile.report === projectPreviewRequest.report)) {
    renderProjectReview();
  }
}

function toggleProjectDiagramZoom(button) {
  const zoomed = button.closest('.project-erd-figure').classList.toggle('zoomed');
  button.setAttribute('aria-pressed', String(zoomed));
  button.textContent = zoomed ? 'Fit diagram' : 'Zoom diagram';
}

function renderProjectErd(report) {
  const uploaded = getUploadedProjectErds();
  const figures = uploaded.length ? uploaded.map((image, index) => ({
    id: `uploaded-erd-${index + 1}`,
    caption: getProjectImageMetadata(image.filename)?.caption || image.filename,
    data_url: `data:${image.media_type};base64,${image.data_base64}`
  })) : report.erd_diagrams || [];
  const diagramHtml = figures.map((figure, index) => {
    const source = /^data:image\/(?:png|jpeg);base64,[A-Za-z0-9+/=]+$/.test(figure.data_url || '') ? figure.data_url : '';
    if (!source) return '<p class="helper">This diagram image is unavailable.</p>';
    return `<figure class="project-erd-figure">
      <div class="project-erd-viewport" tabindex="0" role="region" aria-label="${escapeHtml(figure.caption)}"><img src="${source}" alt="${escapeHtml(figure.caption)}" loading="lazy"></div>
      <figcaption><span>${escapeHtml(figure.caption)}</span><button type="button" onclick="toggleProjectDiagramZoom(this)" aria-pressed="false">Zoom diagram</button><a href="${source}" download="erd-${index + 1}.${source.startsWith('data:image/jpeg') ? 'jpg' : 'png'}">Download full-size image</a></figcaption>
    </figure>`;
  }).join('');
  const dbms = report.context.dbms;
  const relationships = (dbms.relationships || []).map((item, index) =>
    `<tr><th scope="row">R${index + 1}</th><td>${escapeHtml(item.from_entity)}</td><td>${escapeHtml(item.to_entity)}</td><td>${escapeHtml(item.cardinality)}</td><td>${escapeHtml(item.description)}</td></tr>`
  ).join('');
  const entities = (dbms.entities || []).map(entity =>
    `<tr><th scope="row">${escapeHtml(entity.name)}</th><td>${(entity.attributes || []).map(attr => escapeHtml([attr.name, attr.data_type, attr.key, attr.constraints].filter(Boolean).join(' · '))).join('<br>')}</td></tr>`
  ).join('');
  const loading = projectPreviewRequest.report === report && projectPreviewRequest.status === 'loading';
  const error = projectPreviewRequest.report === report ? projectPreviewRequest.error : '';
  const empty = loading
    ? '<p class="helper" role="status">Loading the E-R diagram…</p>'
    : `<p class="helper" role="status">${escapeHtml(error || 'Load the E-R diagram for this saved report.')}</p><button type="button" class="btn btn-secondary" onclick="refreshProjectDiagrams()">Load diagram</button>`;
  return `<div class="project-erd">
    <p class="helper">${uploaded.length ? 'Your uploaded diagram will appear in the Word report.' : 'Drawn from your project entities and relationships. Repeated entity names refer to the same entity across figures.'}</p>
    ${diagramHtml || empty}
    <details class="project-erd-details"><summary>Relationships and cardinalities</summary><div class="project-erd-table"><table><thead><tr><th>ID</th><th>From entity</th><th>To entity</th><th>Cardinality</th><th>Description</th></tr></thead><tbody>${relationships}</tbody></table></div></details>
    <details class="project-erd-details"><summary>All entities and attributes</summary><div class="project-erd-table"><table><thead><tr><th>Entity</th><th>Attributes, types and keys</th></tr></thead><tbody>${entities}</tbody></table></div></details>
  </div>`;
}

const PROJECT_REVIEW_SECTIONS = {
  frontend: [
    ['Abstract', 'abstract'],
    ['1. Introduction: Background', 'introduction_background'],
    ['1. Introduction: Significance', 'introduction_significance'],
    ['2. Problem Definition and Requirements', 'problem_definition'],
    ['3. Proposed Design / Methodology', 'design_methodology'],
    ['4. Results', 'results_summary']
  ],
  dbms: [
    ['1. Introduction', 'introduction'],
    ['2. E-R Diagram', 'erd_description'],
    ['3. Database Schema', 'schema_description'],
    ['4. Use Cases (Problem Statements)', 'use_cases_introduction']
  ]
};

function renderProjectDbmsUseCases(report) {
  const useCases = report.context?.dbms?.use_cases || [];
  if (!useCases.length) return '';
  return `<div class="project-dbms-usecases">${useCases.map((uc, index) => `
    <div class="card" style="margin-top:0.75rem;padding:0.85rem 1rem;">
      <p style="font-weight:650;margin-bottom:0.35rem;">4.${index + 1} ${escapeHtml(uc.title || 'Use Case')}</p>
      ${uc.problem_statement ? `<p style="margin-bottom:0.5rem;">${escapeHtml(uc.problem_statement)}</p>` : ''}
      ${uc.sql ? `<p class="helper" style="font-weight:600;margin-bottom:0.25rem;">a. SQL Query</p><pre class="code-block">${escapeHtml(uc.sql)}</pre>` : ''}
      ${(uc.output_description || uc.screenshot_filename) ? `<p class="helper" style="font-weight:600;margin:0.5rem 0 0.25rem;">b. Screenshot / Output</p>${uc.output_description ? `<p>${escapeHtml(uc.output_description)}</p>` : ''}${uc.screenshot_filename ? `<p class="helper">Screenshot: ${escapeHtml(uc.screenshot_filename)}</p>` : ''}` : ''}
    </div>`).join('')}</div>`;
}

function renderProjectReview() {
  const report = state.projectFile.report;
  byId('reviewTitle').textContent = 'Review Project Report';
  const badge = byId('reviewCountBadge');
  const container = byId('reviewAccordion');
  if (!report) {
    badge.textContent = 'REPORT NOT READY';
    container.innerHTML = '<div class="card" style="text-align:center;color:var(--muted);padding:2rem;">Build the project report before reviewing it.</div>';
    return;
  }

  const definitions = PROJECT_REVIEW_SECTIONS[report.submode] || PROJECT_REVIEW_SECTIONS.dbms;
  const context = report.context;
  const source = report.generation?.source || 'supplied';
  const teamMembers = (report.student?.team_members || context.student?.team_members || []).filter(m => m && (m.name || m.roll_number));
  const factSummary = report.submode === 'frontend'
    ? `${context.frontend.stack.length} technologies · ${context.frontend.pages.length} pages · ${context.project.results.length} results`
    : `${context.dbms.entities.length} entities · ${context.dbms.tables.length} tables · ${context.dbms.use_cases.length} use cases`;
  badge.textContent = `${definitions.length} SECTIONS READY`;

  container.innerHTML = `
    <div class="card" style="margin-bottom:1rem;padding:1rem 1.25rem;">
      <div style="display:flex;justify-content:space-between;gap:1rem;align-items:flex-start;flex-wrap:wrap;">
        <div><p style="font-weight:650;">${escapeHtml(report.title)}</p><p class="helper">${escapeHtml(factSummary)}</p></div>
        <div class="project-review-meta"><span class="badge badge-accent">${escapeHtml(report.submode)}</span><span class="badge badge-muted">${escapeHtml(source)}</span><span class="badge badge-muted">${state.projectFile.images.length} images</span>${teamMembers.length ? `<span class="badge badge-muted">${teamMembers.length} team member${teamMembers.length === 1 ? '' : 's'}</span>` : ''}</div>
      </div>
    </div>` + definitions.map(([label, key], index) => {
      const isOpen = state.expandedExps.has(index);
      const extraBody = key === 'erd_description'
        ? renderProjectErd(report)
        : (key === 'use_cases_introduction' && report.submode === 'dbms' ? renderProjectDbmsUseCases(report) : '');
      return `
        <div class="accordion-item project-review-section" id="proj-sec-${index}">
          <button type="button" class="accordion-header project-accordion-button" id="proj-btn-${index}" onclick="toggleProjectSection(${index})" aria-expanded="${isOpen}" aria-controls="proj-body-${index}">
            <span style="font:0.72rem 'JetBrains Mono',monospace;color:var(--accent);">SEC-${String(index + 1).padStart(2, '0')}</span>
            <span style="font-size:0.9rem;font-weight:600;flex:1;">${escapeHtml(label)}</span>
            ${report.generation?.generated_fields?.includes(key) ? '<span class="badge badge-amber">AI completed</span>' : '<span class="badge badge-muted">Supplied</span>'}
            <i aria-hidden="true" class="fas fa-chevron-down accordion-chevron ${isOpen ? 'open' : ''}" id="proj-chev-${index}"></i>
          </button>
          <div class="accordion-body ${isOpen ? 'open' : ''}" id="proj-body-${index}">
            <div class="project-review-body">${key === 'erd_description' ? extraBody : ''}<p>${escapeHtml(key === 'erd_description' && !report.erd_diagrams?.length ? '' : report.report_sections[key])}</p>${key === 'use_cases_introduction' ? extraBody : ''}</div>
          </div>
        </div>`;
    }).join('');
  if (report.submode === 'dbms' && !report.erd_diagrams?.length && projectPreviewRequest.report !== report) {
    refreshProjectDiagrams();
  }
}

function toggleSectionElement(idx, prefix, fallbackRender) {
  const isOpen = !state.expandedExps.has(idx);
  if (isOpen) state.expandedExps.add(idx);
  else state.expandedExps.delete(idx);
  const body = byId(`${prefix}body-${idx}`);
  if (!body) return fallbackRender();
  body.classList.toggle('open', isOpen);
  byId(`${prefix}chev-${idx}`)?.classList.toggle('open', isOpen);
  byId(`${prefix}btn-${idx}`)?.setAttribute('aria-expanded', String(isOpen));
}

function toggleProjectSection(index) {
  toggleSectionElement(index, 'proj-', renderProjectReview);
}

function reviewBlockHeading(icon, color, label) {
  return `<h4 style="font-size:0.8rem;font-weight:600;color:var(--text-sec);margin-bottom:0.5rem;text-transform:uppercase;letter-spacing:0.05em;"><i aria-hidden="true" class="fas ${icon}" style="margin-right:0.4rem;color:${color};"></i>${label}</h4>`;
}

function renderReview() {
  if (state.config.mode === 'project') return renderProjectReview();
  byId('reviewTitle').textContent = 'Review Results';
  const complete = state.experiments.filter(e => e.status === 'complete');
  byId('reviewCountBadge').textContent = `${complete.length} experiment${complete.length !== 1 ? 's' : ''} ready`;

  const container = byId('reviewAccordion');
  if (complete.length === 0) {
    container.innerHTML = '<div class="card" style="text-align:center;color:var(--muted);padding:2rem;">No experiments were generated successfully.</div>';
    return;
  }

  container.innerHTML = complete.map((exp) => {
    const realIdx = state.experiments.indexOf(exp);
    const isOpen = state.expandedExps.has(realIdx);
    let stepsHtml = '';
    if (expIsCn(exp)) {
      stepsHtml = renderCnReview(exp, realIdx);
    } else if (expIsOs(exp) && exp.steps?.length > 0) {
      stepsHtml = exp.steps.map(step => `
        <div style="margin-bottom:1.25rem;border-left:2px solid var(--accent-border);padding-left:1rem;">
          <p style="font-size:0.85rem;font-weight:600;color:var(--text);margin-bottom:0.4rem;">Step ${step.num}: ${escapeHtml(step.explanation)}</p>
          <div class="code-block" style="margin-bottom:0.5rem;white-space:pre-wrap;">${escapeHtml(step.command)}</div>
          ${step.output ? `<div class="code-block terminal-output" style="white-space:pre-wrap;">${escapeHtml(step.output)}</div>` : ''}
        </div>`).join('');
    } else {
      stepsHtml = `
        <div style="margin-bottom:1rem;">${reviewBlockHeading('fa-code', 'var(--amber)', 'Code')}<div class="code-block">${escapeHtml(exp.code)}</div></div>
        <div>${reviewBlockHeading('fa-terminal', 'var(--success)', 'Output')}<div class="code-block terminal-output">${escapeHtml(exp.output)}</div></div>`;
    }

    return `
      <div class="accordion-item" id="acc-${realIdx}">
        <div class="accordion-header">
          <button class="accordion-toggle" id="btn-${realIdx}" onclick="toggleAccordion(${realIdx})" aria-expanded="${isOpen}" aria-controls="body-${realIdx}">
          <span style="font-size:0.75rem;font-family:'JetBrains Mono',monospace;color:var(--muted);flex-shrink:0;">EXP-${exp.number}</span>
          <span style="font-size:0.9rem;font-weight:600;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-left:0.5rem;padding-right:0.5rem;">${escapeHtml(exp.aim)}</span>
          <span class="badge badge-accent" style="flex-shrink:0;margin-right:0.5rem;">${expIsCn(exp) ? 'CN' : expIsOs(exp) ? 'Linux' : (exp.codeLanguage || state.config.codeLang || 'C').toUpperCase()}</span>
          <i aria-hidden="true" class="fas fa-chevron-down accordion-chevron ${isOpen ? 'open' : ''}" id="chev-${realIdx}"></i>
          </button>
          <button class="btn btn-ghost" style="padding:0.3rem 0.65rem;font-size:0.78rem;flex-shrink:0;margin-right:0.5rem;" onclick="event.stopPropagation();${expIsCn(exp) ? `retryExperiment(${realIdx})` : `openRefineModal(${realIdx})`}">
            <i aria-hidden="true" class="fas fa-wand-magic-sparkles"></i> ${expIsCn(exp) ? 'REGENERATE' : 'REFINE'}
          </button>
        </div>
        <div class="accordion-body ${isOpen ? 'open' : ''}" id="body-${realIdx}">
          <div style="padding:0 1.25rem 1.25rem;">
            <div style="margin-bottom:1.25rem;">${reviewBlockHeading('fa-book-open', 'var(--accent)', 'Theory')}<p style="font-size:0.88rem;color:var(--text-sec);line-height:1.7;white-space:pre-line;">${escapeHtml(exp.theory)}</p></div>
            ${stepsHtml}
          </div>
        </div>
      </div>`;
  }).join('');
}

function toggleAccordion(idx) {
  toggleSectionElement(idx, '', renderReview);
}

/* ============================
   REFINE MODAL
   ============================ */
function openRefineModal(idx) {
  if (!state.experiments[idx]) return;
  state.refineReturnFocus = document.activeElement;
  state.refiningExp = idx;
  byId('refineAim').textContent = state.experiments[idx].aim;
  byId('refineInput').value = '';
  byId('refine-modal').classList.add('open');
  document.body.style.overflow = 'hidden';
  byId('refineInput').focus?.();
}

function closeRefineModal() {
  byId('refine-modal').classList.remove('open');
  state.refiningExp = null;
  document.body.style.overflow = '';
  state.refineReturnFocus?.focus?.();
}

async function applyRefine() {
  const input = byId('refineInput').value.trim();
  if (!input) return showToast('warn', 'Please describe what should change.');
  const idx = state.refiningExp;
  if (idx === null) return;

  closeRefineModal();
  const exp = state.experiments[idx];
  showToast('info', `Refining EXP-${exp.number}...`);
  const { provider, model, apiKey, baseUrl } = genContext();

  try {
    const response = await postJson('/api/refine', {
      aim: exp.aim, change_request: input,
      existing_concept: exp.theory, existing_code: exp.code,
      existing_output: exp.output, existing_steps: exp.steps || [],
      base_url: baseUrl, api_key: apiKey, provider, model,
      mode: exp.detectedMode || (expIsOs(exp) ? 'os' : 'coding'),
      code_language: state.config.codeLang,
      student: state.config.student || {},
      terminal_user: state.config.termUser,
      terminal_host: state.config.termHost
    });
    const data = await response.json();
    if (data.error) throw new Error(data.error);
    applyExperimentData(exp, data);
    persistSession();
    showToast('success', `EXP-${exp.number} refined successfully.`);
    renderReview();
  } catch (err) {
    showToast('error', `Refinement failed: ${err.message}`);
  }
}

/* ============================
   EXPORT
   ============================ */
function projectOutputFilename() {
  const title = state.projectFile.report?.title || `${state.config.projectSubmode || 'Project'} Project Report`;
  const safe = String(title).replace(/[^A-Za-z0-9 _-]+/g, '').trim().replace(/\s+/g, '_').slice(0, 80);
  return `${safe || 'Project_Report'}.docx`;
}

function renderProjectExport() {
  const report = state.projectFile.report;
  byId('classroom-panel').style.display = 'none';
  byId('projectExportImagePanel').style.display = 'grid';
  byId('exportTitle').textContent = 'Project Report Export';
  byId('artifactListTitle').textContent = 'Report Package';
  byId('artifactTotal').textContent = report ? '1 project report' : 'Report unavailable';
  const imageKB = Math.round(state.projectFile.images.reduce((sum, image) => sum + image.bytes, 0) / 1024);
  byId('artifactSize').textContent = `~${Math.max(20, imageKB + 20)} KB source assets`;
  const list = byId('artifactList');
  if (!report) {
    list.innerHTML = '<div class="card" style="color:var(--muted);">Build the report before exporting it.</div>';
    byId('downloadBtn').style.display = 'none';
    return;
  }
  const context = report.context;
  const detail = report.submode === 'frontend'
    ? `${context.project.results.length} result entries · ${state.projectFile.images.length} screenshots`
    : `${context.dbms.use_cases.length} SQL use cases · ${state.projectFile.images.length} screenshots`;
  list.innerHTML = `
    <div style="display:flex;align-items:center;gap:0.75rem;padding:0.8rem 0.9rem;background:var(--bg);border:1px solid var(--border);border-radius:8px;">
      <i aria-hidden="true" class="fas fa-file-word" style="color:var(--accent);font-size:1rem;"></i>
      <div style="min-width:0;flex:1;"><p style="font-size:0.86rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(projectOutputFilename())}</p><p class="helper" style="margin:0;">${escapeHtml(detail)}</p></div>
      <span class="badge badge-accent">${escapeHtml(report.submode)}</span>
    </div>`;

  byId('downloadBtn').style.display = 'flex';
  byId('downloadSuccess').style.display = 'none';
  renderProjectImages();
  renderTerminalLogs('exportTerminal', [
    ['Validated context locked', 'success'],
    ['Times New Roman report styles ready', 'info'],
    [`${state.projectFile.images.length} uploaded image(s) matched by filename`, 'info'],
    ['Table of contents and numbered captions enabled', 'info'],
    ['Word report ready for export', 'success']
  ]);
}

function renderExport() {
  if (state.config.mode === 'project') return renderProjectExport();
  byId('exportTitle').textContent = 'Final Document';
  byId('artifactListTitle').textContent = 'Experiments Included';
  byId('projectExportImagePanel').style.display = 'none';
  byId('downloadBtn').disabled = false;
  byId('classroom-panel').style.display = state.experiments.some(expIsCn) ? 'none' : 'block';
  const complete = state.experiments.filter(e => e.status === 'complete');
  byId('artifactTotal').textContent = `${complete.length} experiment${complete.length !== 1 ? 's' : ''}`;
  byId('artifactSize').textContent = `~${complete.length * 12 + 8} KB estimated`;

  byId('artifactList').innerHTML = complete.map(exp => `
    <div style="display:flex;align-items:center;gap:0.75rem;padding:0.65rem 0.85rem;background:var(--bg);border:1px solid var(--border);border-radius:8px;">
      <i aria-hidden="true" class="fas fa-circle-check" style="color:var(--success);font-size:0.85rem;flex-shrink:0;"></i>
      <span style="font-size:0.75rem;font-family:'JetBrains Mono',monospace;color:var(--muted);flex-shrink:0;">EXP-${exp.number}</span>
      <span style="font-size:0.85rem;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(exp.aim)}</span>
    </div>`).join('');

  byId('downloadBtn').style.display = 'flex';
  byId('downloadSuccess').style.display = 'none';
  renderTerminalLogs('exportTerminal', [
    ['Preparing document export...', 'info'],
    [`Including ${complete.length} experiments`, 'info'],
    ['Applying formatting settings', 'info'],
    ['Generating code blocks', 'info'],
    ['Rendering terminal outputs', 'info'],
    ['Building .docx structure', 'info'],
    ['Document ready for download.', 'success']
  ]);
}

async function downloadDocument() {
  if (state.config.mode === 'project') return downloadProjectDocument();
  const btn = byId('downloadBtn');
  const completeCount = state.experiments.filter(e => e.status === 'complete').length;
  if (completeCount > 30) {
    showToast('warn', `Large export (${completeCount} experiments). This may take a while or be split into smaller batches.`);
  }

  btn.disabled = true;
  btn.innerHTML = '<div class="spinner"></div> Generating...';
  try {
    const settings = getSettings();
    const downloadPayload = getDownloadPayload(settings);
    const downloadRequest = await getDownloadRequest(downloadPayload);
    const compressedLog = downloadRequest.compressedBytes
      ? `, compressed to ${Math.round(downloadRequest.compressedBytes / 1024)} KB`
      : '';
    addExportLog(`Export payload prepared (${Math.round(downloadPayload.bytes / 1024)} KB${compressedLog}, ${downloadPayload.profile.lines}-line output profile).`, 'info');

    await postBlobDownload('/api/download', downloadRequest, settings.outputFilename || 'Generated_Practical_File.docx', 'Server rejected bundle request.');
    showDownloadSuccess(btn, 'Document downloaded successfully.', 'Export successful. Project completed.');
  } catch (err) {
    console.error(err);
    showToast('error', `Bundle export error: ${err.message}`);
    addExportLog(`CRITICAL EXPORT ERROR: ${err.message}`, 'error');
    btn.disabled = false;
    btn.innerHTML = DOWNLOAD_BTN_HTML;
  }
}

async function downloadProjectDocument() {
  const report = state.projectFile.report;
  if (!report) return showToast('warn', 'Build the project report before exporting it.');
  const missingImages = getMissingProjectImages();
  if (missingImages.length) {
    return showToast('warn', `Add all required screenshots before export (${missingImages.length} missing).`);
  }
  const button = byId('downloadBtn');
  button.disabled = true;
  button.innerHTML = '<div class="spinner"></div> Building report...';
  try {
    const filename = projectOutputFilename();
    const body = JSON.stringify({
      submode: state.config.projectSubmode,
      report: projectReportWithoutPreviews(report),
      images: state.projectFile.images.map(({ bytes, ...image }) => image),
      output_filename: filename
    });
    const downloadPayload = { body, bytes: new Blob([body]).size };
    const downloadRequest = await getDownloadRequest(downloadPayload);
    addExportLog(`Project payload prepared (${Math.round(downloadPayload.bytes / 1024)} KB).`, 'info');
    await postBlobDownload('/api/project/download', downloadRequest, filename, 'Project report export was rejected.');
    showDownloadSuccess(button, 'Project report downloaded.', 'Project report exported successfully.');
  } catch (err) {
    addExportLog(`PROJECT EXPORT ERROR: ${err.message}`, 'error');
    showToast('error', `Project export error: ${err.message}`);
    button.disabled = false;
    button.innerHTML = DOWNLOAD_BTN_HTML;
  }
}

function toggleClassroom() {
  const toggle = byId('classroomToggle');
  byId('classroomOptions').style.display = toggle.checked ? 'block' : 'none';
  byId('classroomKnob').style.transform = toggle.checked ? 'translateX(18px)' : 'translateX(0)';
  toggle.parentElement.querySelector('span:first-of-type').style.background = toggle.checked ? 'var(--accent)' : 'var(--border)';
}

/* ============================
   AUTO-DETECT & SYLLABUS PDF
   ============================ */
async function autoDetectAims() {
  const aims = parseAims(state.aimsText);
  if (aims.length === 0) return showToast('warn', 'Write some aims first.');
  showToast('info', 'Analyzing aims...');
  try {
    const res = await postJson('/api/detect', { aims });
    const data = await res.json();
    if (data.error) throw new Error(data.error);

    const dets = data.detections || [];
    const osCount = dets.filter(d => d.mode === 'os').length;
    const cnCount = dets.filter(d => d.mode === 'cn').length;
    const genCount = dets.length - osCount - cnCount;
    if (cnCount) {
      selectMode(cnCount === dets.length ? 'cn' : 'auto');
      return showToast('success', `Detected ${cnCount} CN aim(s). ${cnCount === dets.length ? 'CN mode selected; add student details in Setup.' : 'Using Auto for the mixed batch.'}`);
    }
    const langs = [...new Set(dets.map(d => d.code_language).filter(Boolean))];
    if (osCount > 0 && genCount > 0) {
      selectMode('auto');
      showToast('success', `Mixed batch detected (${osCount} OS, ${genCount} coding). Using Auto mode — each experiment is classified at generation.`);
    } else if (osCount > 0) {
      selectMode('os');
      showToast('success', `Detected: OS practical mode for all ${osCount} aims.`);
    } else {
      selectMode('coding');
      if (langs.length === 1) {
        state.config.codeLang = langs[0];
        const sel = byId('codeLang');
        if (sel) sel.value = langs[0];
      }
      showToast('success', `Detected: General coding${langs.length ? ' (' + langs.join(', ') + ')' : ''}.`);
    }
  } catch (err) {
    showToast('error', `Auto-detect failed: ${err.message}`);
  }
}

function importSyllabusPdf() { byId('pdfInput').click(); }

async function handlePdfImport(e) {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  if (!file.name.toLowerCase().endsWith('.pdf')) return showToast('error', 'Please choose a .pdf file.');

  showToast('info', `Extracting aims from ${file.name}...`);
  const { provider, model, apiKey, baseUrl } = genContext();
  const form = new FormData();
  for (const [k, v] of [['file', file], ['api_key', apiKey], ['provider', provider || 'groq'], ['model', model], ['base_url', baseUrl]]) {
    form.append(k, v);
  }
  try {
    const res = await fetch('/api/extract-aims', { method: 'POST', body: form });
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    if (!data.aims?.length) throw new Error('No aims found in the PDF.');
    aimsEditor.value = data.text || data.aims.join('\n---\n');
    updateEditorDisplay();
    showToast('success', `Extracted ${data.aims.length} aim(s) from syllabus.`);
  } catch (err) {
    showToast('error', `PDF import failed: ${err.message}`);
  }
}

/* ============================
   CLASSROOM BULK VARIATIONS
   ============================ */
const CLASSROOM_MAX_STUDENTS = 12;

async function downloadClassroomZip() {
  const completeExps = state.experiments.filter(e => e.status === 'complete');
  if (completeExps.length === 0) return showToast('warn', 'Generate experiments first.');

  let count = parseInt(byId('studentCount').value, 10) || 0;
  if (count < 2) return showToast('warn', 'Enter at least 2 students.');
  if (count > CLASSROOM_MAX_STUDENTS) {
    count = CLASSROOM_MAX_STUDENTS;
    showToast('warn', `Capped at ${CLASSROOM_MAX_STUDENTS} students to stay within rate limits.`);
  }

  const btn = byId('classroomBtn');
  const original = btn.innerHTML;
  btn.disabled = true;
  const ctx = genContext();
  const profile = EXPORT_PROFILES[0];
  const students = [];

  try {
    for (let s = 0; s < count; s++) {
      btn.innerHTML = `<div class="spinner"></div> Student ${s + 1}/${count}...`;
      const variations = await Promise.all(completeExps.map(async (exp) => {
        try {
          const res = await postJson('/api/generate', buildGeneratePayload(exp.aim, undefined, ctx));
          const data = await res.json();
          if (data.error) throw new Error(data.error);
          return packExperimentForExport(applyExperimentData({ aim: exp.aim }, data), profile);
        } catch {
          return packExperimentForExport(exp, profile);
        }
      }));
      students.push({ name: `Student_${String(s + 1).padStart(2, '0')}`, experiments: variations });
    }

    btn.innerHTML = '<div class="spinner"></div> Zipping...';
    const body = JSON.stringify({ students, settings: getSettings(), mode: state.config.mode === 'auto' ? 'general' : state.config.mode });
    const compressed = await gzipText(body);
    const headers = compressed ? { 'Content-Type': 'application/json', 'X-Content-Encoding': 'gzip' } : { 'Content-Type': 'application/json' };
    await postBlobDownload('/api/classroom-zip', { headers, body: compressed || body }, 'Classroom_Variations.zip', 'Classroom export rejected.');
    showToast('success', `Downloaded ${count} unique variations.`);
  } catch (err) {
    showToast('error', `Classroom export failed: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.innerHTML = original;
  }
}

/* ============================
   CONFETTI & KEYBOARD NAV
   ============================ */
function launchConfetti() {
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
  const canvas = byId('confetti-canvas');
  const ctx = canvas.getContext('2d');
  canvas.width = window.innerWidth;
  canvas.height = window.innerHeight;
  canvas.style.display = 'block';

  const colors = ['#00e5a0', '#f0a030', '#22c55e', '#f59e0b', '#f4f4f5', '#2dd4bf'];
  const particles = Array.from({ length: 120 }, () => ({
    x: canvas.width / 2 + (Math.random() - 0.5) * 100, y: canvas.height / 2,
    vx: (Math.random() - 0.5) * 18, vy: (Math.random() - 0.5) * 18 - 8,
    w: Math.random() * 10 + 4, h: Math.random() * 6 + 2,
    color: colors[Math.floor(Math.random() * colors.length)],
    rot: Math.random() * 360, rotV: (Math.random() - 0.5) * 12,
    opacity: 1, gravity: 0.25 + Math.random() * 0.15
  }));

  (function animate() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    let alive = false;
    for (const p of particles) {
      p.x += p.vx; p.vy += p.gravity; p.y += p.vy;
      p.vx *= 0.99; p.rot += p.rotV; p.opacity -= 0.007;
      if (p.opacity <= 0) continue;
      alive = true;
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rot * Math.PI / 180);
      ctx.globalAlpha = p.opacity;
      ctx.fillStyle = p.color;
      ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
      ctx.restore();
    }
    if (alive) requestAnimationFrame(animate);
    else canvas.style.display = 'none';
  })();
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Tab' && byId('refine-modal').classList.contains('open')) {
    const controls = [...$$('#refine-modal button, #refine-modal textarea')];
    const [first, last] = [controls[0], controls[controls.length - 1]];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
  }
  if (e.key === 'Escape') {
    if (byId('refine-modal').classList.contains('open')) closeRefineModal();
    closeSidebar();
  }
});

/* ============================
   STORAGE & SESSION PERSISTENCE
   ============================ */
const STORAGE_FIELDS = [
  ['practigen_api_key_v6', '#apiKey', 'apiKey', '', false],
  ['practigen_code_language_v5', '#codeLang', 'codeLang', 'c', false],
  ['practigen_term_user_v5', '#termUser', 'termUser', 'student', false],
  ['practigen_term_host_v5', '#termHost', 'termHost', 'ubuntu', false],
  ['practigen_endpoint_v1', '#apiEndpoint', 'baseUrl', '', true],
  ['practigen_model_v6', '#customModel', 'model', '', true]
];

function saveToLocalStorage() {
  genContext();
  for (const [key, sel, , , trim] of STORAGE_FIELDS) {
    const value = $(sel).value;
    localStorage.setItem(key, trim ? value.trim() : value);
  }
  localStorage.setItem('practigen_jev_quality_gate_v1', String($('#jevQualityGate').checked));
}

function loadFromLocalStorage() {
  for (const [key, sel, , fallback] of STORAGE_FIELDS) {
    $(sel).value = localStorage.getItem(key) || fallback;
  }
  $('#jevQualityGate').checked = localStorage.getItem('practigen_jev_quality_gate_v1') === 'true';
}

const SESSION_KEY = 'practigen_session_v6';

function readSavedSession() {
  try { return JSON.parse(sessionStorage.getItem(SESSION_KEY) || 'null'); }
  catch { return null; }
}

function persistSession() {
  clearTimeout(projectPersistTimer);
  projectPersistTimer = null;
  try {
    const projectFile = {
      ...state.projectFile,
      generationStatus: state.projectFile.report ? 'complete' : 'idle',
      report: projectReportWithoutPreviews(state.projectFile.report),
      prompt: '',
      images: []
    };
    sessionStorage.setItem(SESSION_KEY, JSON.stringify({
      experiments: state.experiments,
      config: state.config,
      aimsText: state.aimsText,
      projectFile,
      savedAt: Date.now()
    }));
  } catch (err) {
    console.warn('Could not persist session', err);
  }
}

function maybeOfferRestore() {
  const saved = readSavedSession();
  const hasExperiments = Boolean(Array.isArray(saved?.experiments) && saved.experiments.length > 0);
  const hasProject = savedHasProject(saved);
  if (!hasExperiments && !hasProject) return;

  const done = hasProject ? (saved.projectFile.report ? 1 : 0) : saved.experiments.filter(e => e.status === 'complete').length;
  const banner = byId('restoreBanner');
  if (!banner) return;
  byId('restoreText').textContent = hasProject
    ? `Previous project context found${done ? ' with a completed report' : ''}. Restore?`
    : `Previous session found — ${done} experiment${done !== 1 ? 's' : ''} ready. Restore?`;
  banner.style.display = 'flex';
}

function restoreSession() {
  const saved = readSavedSession();
  if (!saved) return;

  state.experiments = saved.experiments || [];
  state.config = { ...state.config, ...(saved.config || {}) };
  state.aimsText = saved.aimsText || '';
  state.projectFile = { ...createEmptyProjectFileState(), ...(saved.projectFile || {}), images: [] };
  state.generationComplete = state.config.mode === 'project'
    ? Boolean(state.projectFile.report)
    : state.experiments.some(exp => exp.status === 'complete');

  selectMode(state.config.mode);
  if (state.config.provider && !['groq', 'custom'].includes(state.config.provider) && !state.config.baseUrl) {
    state.config.apiKey = '';
    state.config.model = '';
    showToast('warn', 'This session used a removed provider preset. Set its endpoint, model and key in Setup before generating again.');
  }
  delete state.config.provider;
  delete state.config.modelCardId;
  for (const [, sel, configKey, fallback] of STORAGE_FIELDS) {
    $(sel).value = state.config[configKey] || fallback;
  }

  const banner = byId('restoreBanner');
  if (banner) banner.style.display = 'none';

  if (state.config.mode === 'project') {
    if (state.config.projectSubmode) selectProjectSubmode(state.config.projectSubmode, true);
    byId('projectContextInput').value = state.projectFile.rawContext || '';
    showToast('success', state.projectFile.report ? 'Project report restored. Re-add images before export.' : 'Project context restored.');
    navigate(state.projectFile.report ? 'review' : 'aims');
    return;
  }

  state.config.student ||= state.experiments.find(expIsCn)?.cn.profile || {};
  for (const [id, key] of [['cnName', 'name'], ['cnRoll', 'roll'], ['cnSection', 'section']]) {
    $('#' + id).value = state.config.student?.[key] || '';
  }
  showToast('success', 'Session restored.');
  navigate('review');
}

function clearSession() {
  sessionStorage.removeItem(SESSION_KEY);
  const banner = byId('restoreBanner');
  if (banner) banner.style.display = 'none';
  showToast('info', 'Saved session cleared.');
  renderRecentSessions();
}

/* ============================
   INIT
   ============================ */
function init() {
  window.addEventListener?.('resize', revealActiveStep);
  initDashboard();
  loadFromLocalStorage();
  updateEditorDisplay();
  byId('projectContextInput').addEventListener('input', (event) => {
    markProjectContextStale(event.target.value, true);
  });

  maybeOfferRestore();
  if (window.location?.search) {
    const mode = new URLSearchParams(window.location.search).get('mode');
    if (['project', 'lab', 'custom'].includes(mode)) {
      selectMainMode(mode);
      navigate('setup');
    }
  }
}

init();
