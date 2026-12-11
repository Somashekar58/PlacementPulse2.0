let Y = [];
let OFF = [];
let UNI = [];
let D = {};
let TOP_COMP = [];
let RANKINGS = null;
let CHARTS = null;
let COMPARISON = null;
let COMPANY_NAMES = [];
let yr = -1;
let dp = 'All';
let cohort = 'All';
let reach = 'All';
let activeTab = 'overview';

const DC = ['#4338ca','#e0457b','#0f9d8f','#e9a60c','#9b5de5','#2bb3d4','#f2766b','#7fb92a','#1f7a8c','#fb923c','#6d7cff'];
const API_BASE_URL = String(window.PLACEMENTPULSE_API_BASE_URL || '').replace(/\/+$/, '');
const apiUrl = path => API_BASE_URL + path;
const KANNADA_VIEW_LABEL = 'ಕನ್ನಡದಲ್ಲಿ ನೋಡಿ';
const SPEAKER_LISTEN = String.fromCodePoint(0x1f50a) + ' Listen';
const SPEAKER_STOP = String.fromCodePoint(0x23f9) + ' Stop';
const languageMode = () => $('#language-mode')?.value || 'auto';
const hasKannada = value => Array.from(value).some(char => char.codePointAt(0) >= 0x0C80 && char.codePointAt(0) <= 0x0CFF);
const responseLanguage = query => languageMode() === 'auto' ? (hasKannada(query) || /\b(yava|yaava|hec+chu|yestu|eshtu|varshagalalli|ralli|kannada|kannadadalli|hegide|yavudu|ati)\b|students\s+na\s+hire/i.test(query) ? 'kn' : 'en') : languageMode();
const $ = selector => document.querySelector(selector);
const fmt = value => Number(value).toLocaleString('en-IN');
const tip = $('#tip');

function esc(value) {
 return String(value).replace(/[&<>"']/g, char => ({
  '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
 }[char]));
}
function repairKannada(value) {
 let repaired = value;
 for (let pass = 0; pass < 3; pass++) {
  try {
   const bytes = Uint8Array.from(Array.from(repaired, char => char.codePointAt(0) & 255));
   const decoded = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
   if (decoded === repaired) break;
   repaired = decoded;
  } catch (_) { break; }
 }
 return repaired;
}

document.addEventListener('mousemove', event => {
 const target = event.target.closest('[data-tip]');
 if (target) {
  tip.innerHTML = target.dataset.tip;
  tip.style.opacity = 1;
  tip.style.left = Math.min(event.clientX + 14, innerWidth - 190) + 'px';
  tip.style.top = event.clientY + 14 + 'px';
 } else {
  tip.style.opacity = 0;
 }
});

$('#theme').onclick = () => {
 const root = document.documentElement;
 root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
};

$('#notifications').onclick = () => {
 const menu = $('#notification-popover');
 menu.hidden = !menu.hidden;
};
document.addEventListener('click', event => {
 if (!event.target.closest('#notifications') && !event.target.closest('#notification-popover')) $('#notification-popover').hidden = true;
});
document.querySelectorAll('.side-link').forEach(button => button.addEventListener('click', () => {
 const view = button.dataset.view;
 document.querySelectorAll('.side-link').forEach(item => item.classList.toggle('selected', item === button));
 if (view === 'compare') { setTab('compare'); window.scrollTo({top:0,behavior:'smooth'}); }
 else if (view === 'rankings') { setTab('overview'); setTimeout(() => $('#rk').scrollIntoView({behavior:'smooth'}), 30); }
 else if (view === 'assistant') { setTab('overview'); setTimeout(() => $('#q').focus({preventScroll:true}), 30); $('#q').scrollIntoView({behavior:'smooth',block:'center'}); }
 else if (view === 'help') { setTab('overview'); $('.trust').scrollIntoView({behavior:'smooth'}); }
 else { setTab('overview'); window.scrollTo({top:0,behavior:'smooth'}); }
}));
$('#global-search').onkeydown = event => {
 if (event.key !== 'Enter') return;
 const query = event.target.value.trim();
 if (!query) return;
 $('#q').value = query; setTab('overview'); ask(query);
};

const K = [
 ['Total offers','--c1','--c2','M3 7h18v13H3zM8 7V4h8v3'],
 ['Unique placed students','--v1','--v2','M16 20v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M9.5 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM21 20v-2a4 4 0 0 0-3-3.9'],
 ['Recruiting companies','--a1','--a2','M4 21V6l8-3 8 3v15M9 21v-5h6v5M9 9h1M14 9h1M9 12h1M14 12h1'],
 ['Departments','--e1','--e2','M3 9l9-5 9 5-9 5zM7 12v5c3 2 7 2 10 0v-5']
];

function renderKpis(values) {
 $('#kpis').innerHTML = K.map((item, index) =>
  `<div class="glass kpi" style="--a:var(${item[1]});--b:var(${item[2]})"><div class="ico"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${item[3]}"/></svg></div><div class="v sk" id="kv${index}">0000</div><div class="l">${item[0]}</div></div>`
 ).join('');
 setTimeout(() => values.forEach((value, index) => {
  const element = $('#kv' + index);
  if (!element) return;
  element.classList.remove('sk');
  const started = performance.now();
  (function animate(now) {
   const progress = Math.min(1, (now - started) / 900);
   element.textContent = fmt(Math.round(value * (1 - Math.pow(1 - progress, 3))));
   if (progress < 1) requestAnimationFrame(animate);
  })(started);
 }), 300);
}

const B = (text, color) => `<span class="bd" style="--t:${color}">${text}</span>`;
const bl='#8b5cf6',vi='#8b5cf6',am='#e9a60c',te='#4338ca',pk='#e0457b',gr='#0f9d8f';

function highlightAnswer(text) {
 let html = esc(text);
 const tokens = [];
 const mark = (pattern, color) => {
  html = html.replace(pattern, match => {
   const index = tokens.push(B(match, color)) - 1;
   return String.fromCharCode(0xe000 + index);
  });
 };
 mark(/\b202[2-5]\s*[-\u2013/]\s*2[3-6]\b/g, am);
 mark(/\b(CSE|ECE|ISE|CIVIL|Mechanical|MBA|MCA|BCA|CSBS|AI|DS)\b/gi, bl);
 COMPANY_NAMES.forEach(company => {
  const escaped = company.replace(/[.*+?^$(){}|[\]\\]/g, '\\$&');
  mark(new RegExp('\\b' + escaped + '\\b', 'gi'), te);
 });
 mark(/\b\d+(?:,\d+)*(?:\.\d+)?\b/g, pk);
 return html.replace(/[\uE000-\uF8FF]/g, token => tokens[token.charCodeAt(0) - 0xe000] || token);
}
function showAnswer(question, answer, facts, highlight, suggestions = [], selectedLanguage = null) {
 const list = Array.isArray(facts) ? facts : [];
 const answerHtml = highlight ? highlightAnswer(answer) : esc(answer);
 const answerLang = selectedLanguage === 'kn' || selectedLanguage === 'en' ? selectedLanguage : responseLanguage(question);
 const factsHtml = list.length
  ? `<details><summary>Facts used (${list.length})</summary><div class="facts">${list.map((fact, index) => `<span class="fc" style="--t:${[bl,vi,am,gr][index % 4]}">${esc(fact)}</span>`).join('')}</div></details>`
  : '';
 const followups = suggestions.length ? `<div class="followups">${suggestions.map(item => `<button class="chip followup">${esc(item)}</button>`).join('')}</div>` : '';
 $('#ans').innerHTML = `<div class="q">${esc(question)}<button class="speak-reply" type="button" aria-label="Speak this reply" title="Speak reply">🔊</button></div><p>${answerHtml}</p>${factsHtml}${followups}`;
 $('#ans').querySelectorAll('.bd').forEach((badge, index) => {
  badge.style.animationDelay = (.15 + index * .06) + 's';
 });
 $('#ans .speak-reply').textContent = SPEAKER_LISTEN;
 $('#ans').dataset.english = answer;
 $('#ans').dataset.displayLang = answerLang;
 if (highlight && answerLang === 'en') {
  const tools = document.createElement('div'); tools.className = 'answer-tools';
  tools.innerHTML = `<button class="translate-reply" type="button">${esc(repairKannada('à²•à²¨à³à²¨à²¡à²¦à²²à³à²²à²¿ à²¨à³‹à²¡à²¿'))}</button>`;
  $('#ans').appendChild(tools);
  tools.querySelector('.translate-reply').textContent = KANNADA_VIEW_LABEL;
 }
 $('#ans').classList.remove('streaming');
}

const QUESTIONS = [
 'Which company hired the most CSE students in 2024-25?',
 'How did ECE placements change over four years?',
 'Compare CSE and ECE placements across all four years.',
 'What is the difference between total offers and placed students?'
];
const CHIP_COLORS = [te,vi,am,pk];
$('#chips').innerHTML = QUESTIONS.map((question, index) =>
 `<button class="chip" style="--t:${CHIP_COLORS[index]}" data-i="${index}">${esc(question)}</button>`
).join('');
const KANNADA_QUESTIONS = [
 '2025-26ralli ati hecchu offers needida companies yavuvu?',
 'ಕಳೆದ 4 ವರ್ಷಗಳಲ್ಲಿ CSE ಮತ್ತು ECE ಪ್ಲೇಸ್‌ಮೆಂಟ್ ಹೋಲಿಕೆ ಹೇಗಿದೆ?'
];
$('#kn-chips').innerHTML = KANNADA_QUESTIONS.map(question => `<button class="chip" style="--t:#0f9d8f" data-kannada="true">${esc(repairKannada(question))}</button>`).join('');

let latestChatRequest = 0;
async function ask(text, fromMic = false) {
 const question = text.trim();
 if (!question) return;
 const requestId = ++latestChatRequest;
 $('#empty').style.opacity = .55;
 $('#ans').classList.add('streaming');
 $('#ans').innerHTML = `<div class="q">${esc(question)}</div><div class="eq"><i></i><i></i><i></i><i></i><i></i></div><p></p><div class="sk" style="height:14px;width:80%"></div>`;
 try {
  const response = await fetch(apiUrl('/chat'), {
   method: 'POST',
   headers: {'Content-Type':'application/json'},
    body: JSON.stringify({question, language:languageMode()})
  });
  if (!response.ok) {
   let detail = 'PlacementPulse could not answer this question.';
   try { detail = (await response.json()).detail || detail; } catch (_) {}
   throw new Error(detail);
  }
  if (!response.body) throw new Error('The chat response stream is unavailable.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '', data = null, streamedAnswer = '';
  const consumeEvent = block => {
   const lines = block.split('\n');
   const eventName = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
   const dataText = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
   if (!dataText) return;
   let payload;
   try { payload = JSON.parse(dataText); } catch (_) { return; }
   if (eventName === 'done') { data = payload; return; }
   if (payload.reset) {
    streamedAnswer = '';
    const preview = $('#ans p');
    if (preview) preview.textContent = '';
   }
   if (typeof payload.token === 'string') {
    streamedAnswer += payload.token;
    const preview = $('#ans p');
    if (preview) preview.innerHTML = highlightAnswer(streamedAnswer) + '<span class="typing-cursor"></span>';
   }
  };
  while (true) {
   const {value, done} = await reader.read();
   if (done) break;
   buffer = (buffer + decoder.decode(value, {stream:true})).replace(/\r\n/g, '\n');
   const events = buffer.split('\n\n');
   buffer = events.pop();
   events.forEach(consumeEvent);
  }
  buffer = (buffer + decoder.decode()).replace(/\r\n/g, '\n').trim();
  if (buffer) consumeEvent(buffer);
  if (!data) throw new Error('PlacementPulse returned an incomplete response.');
  if (requestId !== latestChatRequest) return;
  const groundedFallback = data.status === 'error' && Array.isArray(data.facts_used) && data.facts_used.length > 0;
  const visibleAnswer = groundedFallback ? data.facts_used.join('\n') : data.answer;
  const hasAnswer = data.status === 'ok' || groundedFallback;
  showAnswer(question, visibleAnswer, data.facts_used, hasAnswer, data.suggestions || [], data.language);
  $('#empty').style.opacity = hasAnswer ? .55 : 1;
  if (fromMic && $('#auto-speak').checked && hasAnswer) speakReply(visibleAnswer, $('#ans').dataset.displayLang || responseLanguage(question));
 } catch (error) {
  if (requestId !== latestChatRequest) return;
  showAnswer(question, error instanceof Error ? error.message : 'Unable to reach PlacementPulse. Please try again.', []);
  $('#empty').style.opacity = 1;
 }
}

$('#chips').onclick = event => {
 const chip = event.target.closest('.chip');
 if (!chip) return;
 const question = QUESTIONS[Number(chip.dataset.i)];
 $('#q').value = question;
 ask(question);
};
$('#kn-chips').onclick = event => {
 const chip = event.target.closest('.chip'); if (!chip) return;
 $('#language-mode').value = 'kn'; $('#q').value = chip.textContent; ask(chip.textContent);
};
$('#ans').onclick = event => {
 const translate = event.target.closest('.translate-reply');
 if (translate) {
  const answer = $('#ans').dataset.english || '';
  if ($('#ans').dataset.kannada) {
   const showEnglish = $('#ans').dataset.displayLang === 'kn';
   $('#ans p').textContent = showEnglish ? answer : $('#ans').dataset.kannada;
   $('#ans').dataset.displayLang = showEnglish ? 'en' : 'kn';
   translate.textContent = showEnglish ? KANNADA_VIEW_LABEL : 'View in English';
  } else {
   translate.disabled = true; translate.textContent = "Translating...";
   fetch(apiUrl('/translate-kn'), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({english_answer:answer})})
    .then(async response => { const data = await response.json(); if (!response.ok) throw new Error(data.detail || 'Translation unavailable'); return data.kannada_answer; })
    .then(kannada => { $('#ans').dataset.kannada = kannada; $('#ans').dataset.displayLang = 'kn'; $('#ans p').textContent = kannada; translate.textContent = 'View in English'; })
    .catch(error => { translate.textContent = 'Translation unavailable'; console.warn(error); })
    .finally(() => { translate.disabled = false; });
  }
  return;
 }
 const speak = event.target.closest('.speak-reply');
 if (speak) { const text = $('#ans p')?.innerText || ''; speakReply(text, $('#ans').dataset.displayLang || responseLanguage($('#ans .q')?.innerText || ''), speak); return; }
 const button = event.target.closest('.followup');
 if (!button) return;
 $('#q').value = button.textContent;
 ask(button.textContent);
};
$('#ask').onclick = () => ask($('#q').value);

let activeAudio = null;
let activeAudioUrl = null;
let activeSpeakerButton = null;
async function speakReply(text, lang, button = null) {
 if (activeAudio && button === activeSpeakerButton) {
  activeAudio.pause(); activeAudio = null;
  if (activeAudioUrl) URL.revokeObjectURL(activeAudioUrl);
  activeAudioUrl = null;
  if (activeSpeakerButton) activeSpeakerButton.textContent = SPEAKER_LISTEN;
  activeSpeakerButton = null;
  return;
 }
 if (activeAudio) activeAudio.pause();
 if (activeAudioUrl) URL.revokeObjectURL(activeAudioUrl);
 activeAudio = null; activeAudioUrl = null;
 if (activeSpeakerButton) activeSpeakerButton.textContent = SPEAKER_LISTEN;
 activeSpeakerButton = button;
 try {
  const response = await fetch(apiUrl('/tts'), {
   method:'POST', headers:{'Content-Type':'application/json'},
   body:JSON.stringify({text, lang:lang === 'kn' ? 'kn' : 'en', gender:'female'})
  });
  if (!response.ok) {
   let detail = 'Speech synthesis is unavailable.';
   try { detail = (await response.json()).detail || detail; } catch (_) {}
   throw new Error(detail);
  }
  const blob = await response.blob();
  if (!blob.size) throw new Error('Speech synthesis returned no audio.');
  activeAudioUrl = URL.createObjectURL(blob);
  activeAudio = new Audio(activeAudioUrl);
  if (button) button.textContent = SPEAKER_STOP;
  const clearPlayback = () => {
   if (activeAudioUrl) URL.revokeObjectURL(activeAudioUrl);
   activeAudio = null; activeAudioUrl = null;
   if (button) button.textContent = SPEAKER_LISTEN;
   activeSpeakerButton = null;
  };
  activeAudio.onended = clearPlayback;
  activeAudio.onerror = () => {
   clearPlayback();
   showVoiceError('Audio playback failed. Try listening again.');
  };
  await activeAudio.play();
 } catch (error) {
  if (activeAudioUrl) URL.revokeObjectURL(activeAudioUrl);
  activeAudio = null; activeAudioUrl = null; activeSpeakerButton = null;
  if (button) button.textContent = SPEAKER_LISTEN;
  showVoiceError(error instanceof Error ? error.message : 'Speech synthesis is unavailable.');
 }
}

function showVoiceError(message) {
 let status = $('#ans .voice-error');
 if (!status) {
  status = document.createElement('p');
  status.className = 'voice-error';
  $('#ans').appendChild(status);
 }
 status.textContent = message;
}

const micButton = $('#mic'), waveform = $('#waveform');
let recorder = null, recorderStream = null, recordingTimer = null, recognition = null, recorderStartedAt = 0;
async function startRecorderFallback() {
 try {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new Error('Use HTTPS or localhost and allow microphone access to record audio.');
  recorderStream = await navigator.mediaDevices.getUserMedia({audio:true});
  const chunks = [];
  const preferredMime = ['audio/webm;codecs=opus','audio/webm','audio/mp4'].find(type => MediaRecorder.isTypeSupported?.(type));
  recorder = preferredMime ? new MediaRecorder(recorderStream, {mimeType:preferredMime}) : new MediaRecorder(recorderStream);
  recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
  recorder.onstop = async () => {
   const blob = new Blob(chunks, {type:recorder.mimeType || 'audio/webm'});
   recorderStream.getTracks().forEach(track => track.stop()); recorderStream = null;
   try {
    const duration = Math.min(Date.now() - recorderStartedAt, 25000);
    const response = await fetch(apiUrl('/transcribe'), {method:'POST',headers:{'Content-Type':blob.type,'X-Audio-Duration-Ms':String(duration)},body:blob});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Transcription failed');
    $('#q').value = result.text || ''; if (result.text) ask(result.text, true);
   } catch (error) { showAnswer('Voice input', error.message || 'Transcription is unavailable.', []); }
   waveform.classList.remove('on'); micButton.classList.remove('recording');
  };
  recorder.start(); recorderStartedAt = Date.now(); waveform.classList.add('on'); micButton.classList.add('recording');
  recordingTimer = setTimeout(() => { if (recorder?.state === 'recording') recorder.stop(); }, 25000);
 } catch (error) { showAnswer('Voice input', error.message || 'Microphone access is unavailable. Check browser permission and try again.', []); }
}
function stopVoiceCapture() {
 clearTimeout(recordingTimer);
 if (recognition) { const active = recognition; recognition = null; try { active.stop(); } catch (_) {} }
 if (recorder?.state === 'recording') recorder.stop();
 micButton.classList.remove('recording');
}
micButton.onclick = () => {
 if (micButton.classList.contains('recording')) { stopVoiceCapture(); return; }
 const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
 if (!Speech) { startRecorderFallback(); return; }
 const speech = new Speech(); recognition = speech;
 let usingRecorderFallback = false;
 speech.lang = languageMode() === 'kn' || (languageMode() === 'auto' && hasKannada($('#q').value)) ? 'kn-IN' : 'en-IN';
 speech.interimResults = true; speech.continuous = false;
 speech.onstart = () => { micButton.classList.add('recording'); waveform.classList.add('on'); };
 speech.onresult = event => { $('#q').value = Array.from(event.results).map(item => item[0].transcript).join(''); };
 speech.onerror = () => { usingRecorderFallback = true; recognition = null; waveform.classList.remove('on'); micButton.classList.remove('recording'); startRecorderFallback(); };
 speech.onend = () => { const text = $('#q').value.trim(); recognition = null; waveform.classList.remove('on'); micButton.classList.remove('recording'); if (!usingRecorderFallback && text) ask(text, true); };
 try { speech.start(); } catch (_) { startRecorderFallback(); }
};

$('#q').onkeydown = event => {
 if (event.key === 'Enter') ask(event.target.value);
};
showAnswer('Ready when you are','Ask a placement question or choose an example to see a grounded answer and its retrieved facts.',[]);

function line(element, series, options) {
 if (!series.length || !Y.length) {
  element.textContent = 'No chart data is available.';
  return;
 }
 const width = 560, height = 250, pad = {left:38,right:16,top:14,bottom:28};
 const max = Math.ceil(Math.max(...series.flatMap(item => item.values), 10) * 1.1 / 10) * 10 || 10;
 const x = index => pad.left + index * (width - pad.left - pad.right) / Math.max(1, Y.length - 1);
 const y = value => height - pad.bottom - value / max * (height - pad.top - pad.bottom);
 let content = '';
 for (let index = 0; index <= 4; index++) {
  const lineY = y(max * index / 4);
  content += `<line x1="${pad.left}" x2="${width-pad.right}" y1="${lineY}" y2="${lineY}" stroke="var(--line)"/><text x="${pad.left-6}" y="${lineY+4}" text-anchor="end">${Math.round(max*index/4)}</text>`;
 }
 Y.forEach((year, index) => {
  content += `<text x="${x(index)}" y="${height-8}" text-anchor="middle">${esc(year)}</text>`;
 });
 let definitions = '';
 series.forEach((item, index) => {
  const points = item.values.map((value, pointIndex) => [x(pointIndex), y(value)]);
  const path = points.map((point, pointIndex) => (pointIndex ? 'L' : 'M') + point[0] + ' ' + point[1]).join('');
  if (options && options.area) {
   definitions += `<linearGradient id="ga${index}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${item.color}" stop-opacity=".4"/><stop offset="1" stop-color="${item.color}" stop-opacity="0"/></linearGradient>`;
   content += `<path class="ar" d="${path}L${x(Y.length-1)} ${height-pad.bottom}L${x(0)} ${height-pad.bottom}Z" fill="url(#ga${index})"/>`;
  }
  content += `<path class="dr" pathLength="1" d="${path}" fill="none" stroke="${item.color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`;
  points.forEach((point, pointIndex) => {
   const label = `<b>${esc(item.name)}</b><br>${esc(Y[pointIndex])}: ${item.values[pointIndex]}`;
   content += `<circle class="pt" cx="${point[0]}" cy="${point[1]}" r="5" fill="var(--bg)" stroke="${item.color}" stroke-width="2.5"/><circle cx="${point[0]}" cy="${point[1]}" r="14" fill="transparent" data-tip="${label}"/>`;
  });
 });
 element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="100%"><defs>${definitions}</defs>${content}</svg>`;
}

function renderDepartmentDonut() {
 const departments = CHARTS.department_shares || [];
 const total = CHARTS.kpis.total_offers;
 if (!total) return;
 let offset = 0;
 const radius = 62, circumference = 2 * Math.PI * radius;
 const arcs = departments.map((item, index) => {
  const name = item.department, offers = item.total_offers;
  const fraction = item.share_percent / 100;
  const color = DC[index % DC.length];
  const arc = `<circle cx="80" cy="80" r="${radius}" fill="none" stroke="${color}" stroke-width="16" stroke-linecap="round" stroke-dasharray="${Math.max(0,fraction*circumference-5)} ${circumference}" stroke-dashoffset="${-offset*circumference-2.5}" data-tip="<b>${esc(name)}</b><br>${offers} offers (${(fraction*100).toFixed(1)}%)"/>`;
  offset += fraction;
  return arc;
 }).join('');
 const labels = departments.map((item, index) =>
  `<span><i style="background:${DC[index % DC.length]}"></i>${esc(item.department)} ${item.share_percent}%</span>`
 ).join('');
 $('#c4').innerHTML = `<svg viewBox="0 0 160 160" width="190" height="190" style="transform:rotate(-90deg)">${arcs}<g style="transform:rotate(90deg);transform-origin:80px 80px"><text x="80" y="82" text-anchor="middle" style="font:700 24px var(--num);fill:var(--ink)">${fmt(total)}</text><text x="80" y="98" text-anchor="middle">total offers</text></g></svg><div class="dl">${labels}</div>`;
}

function renderRankings() {
 if (!RANKINGS) return;
 const year = yr < 0 ? null : Y[yr];
 const companyData = dp === 'All'
  ? (year ? RANKINGS.by_year[year] : RANKINGS.overall)
  : (year
   ? RANKINGS.by_department[dp].by_year[year]
   : RANKINGS.by_department[dp].overall);
 if (!companyData) return;
 const uniqueCompanies = Object.fromEntries(companyData.companies_by_unique_placed.map(item => [item.company, item.unique_placed_students]));
 let companyRows = companyData.companies_by_offers.map(item =>
  [item.company, item.total_offers, uniqueCompanies[item.company] || 0]
 );
 companyRows = companyRows.filter(row => {
  const profile = RANKINGS.company_profiles[row[0]] || {};
  const activeYears = profile.active_years || [];
  const cohortMatch = cohort === 'All'
   || (cohort === 'Loyal (4 Yrs)' && activeYears.length === 4)
   || (cohort === 'Returning' && profile.retention_cohort === 'Returning')
   || (cohort === 'New in 2025-26' && profile.retention_cohort === 'New Entrant' && activeYears.includes('2025-26'));
  const reachMatch = reach === 'All' || profile.branch_diversity === reach;
  return cohortMatch && reachMatch;
 }).slice(0, 15);
 let departmentRows;
 if (year) {
  const yearData = RANKINGS.by_year[year];
  const uniqueDepartments = Object.fromEntries(yearData.departments_by_unique_placed.map(item => [item.department, item.unique_placed_students]));
  departmentRows = yearData.departments_by_offers
   .filter(item => dp === 'All' || item.department === dp)
   .map(item => [item.department, item.total_offers, uniqueDepartments[item.department] || 0]);
 } else {
  departmentRows = (CHARTS.multi_offer_ratios.by_department || [])
   .filter(item => dp === 'All' || item.department === dp)
   .map(item => [item.department, item.total_offers, item.unique_placed_students]);
 }
 const table = (rows, heading) => {
  const maximum = Math.max(...rows.map(row => row[1]), 1);
  return `<thead><tr><th>#</th><th>${heading}</th><th class="r">Total offers</th><th class="r">Unique placed</th></tr></thead><tbody>${rows.map((row,index) => `<tr><td><span class="rk ${['g1','g2','g3'][index]||''}">${index+1}</span></td><td>${esc(row[0])}<div class="mb"><i style="width:${row[1]/maximum*100}%"></i></div></td><td class="r">${fmt(row[1])}</td><td class="r">${fmt(row[2])}</td></tr>`).join('')}</tbody>`;
 };
 $('#t1').innerHTML = table(companyRows, 'Company');
 $('#t2').innerHTML = table(departmentRows, 'Department');
}

function syncUrl() {
 const params = new URLSearchParams(location.search);
 yr < 0 ? params.delete('year') : params.set('year', Y[yr]);
 dp === 'All' ? params.delete('dept') : params.set('dept', dp);
 cohort === 'All' ? params.delete('cohort') : params.set('cohort', cohort);
 reach === 'All' ? params.delete('reach') : params.set('reach', reach);
 params.set('tab', activeTab);
 history.replaceState(null, '', location.pathname + (params.size ? '?' + params.toString() : '') + location.hash);
}

function setTab(tab) {
 activeTab = tab === 'compare' ? 'compare' : 'overview';
 $('#overview-panel').hidden = activeTab !== 'overview';
 $('#compare-panel').hidden = activeTab !== 'compare';
 document.querySelectorAll('.tab-btn').forEach(button => button.classList.toggle('on', button.dataset.tab === activeTab));
 syncUrl();
}

function renderFilterPills(target, values, selected, onPick) {
 target.innerHTML = values.map(value => `<button class="filter-pill ${value === selected ? 'on' : ''}" data-value="${esc(value)}">${esc(value)}</button>`).join('');
 target.onclick = event => {
  const button = event.target.closest('.filter-pill');
  if (button) onPick(button.dataset.value);
 };
}

function setupFilters() {
 renderFilterPills($('#cohort-pills'), ['All','Loyal (4 Yrs)','Returning','New in 2025-26'], cohort, value => {
  cohort = value; setupFilters(); renderRankings(); syncUrl();
 });
 renderFilterPills($('#reach-pills'), ['All','Campus-Wide','Multi-Branch','Single-Branch'], reach, value => {
  reach = value; setupFilters(); renderRankings(); syncUrl();
 });
}

function renderComparison() {
 if (!COMPARISON) return;
 const kind = $('#compare-kind').value;
 const records = kind === 'company' ? COMPARISON.companies : COMPARISON.departments;
 const names = Object.keys(records).sort((a,b) => a.localeCompare(b));
 const fill = (select, selected) => {
  select.innerHTML = names.map(name => `<option value="${esc(name)}">${esc(name)}</option>`).join('');
  if (selected && names.includes(selected)) select.value = selected;
 };
 const oldA = $('#compare-a').value, oldB = $('#compare-b').value;
 fill($('#compare-a'), oldA);
 fill($('#compare-b'), oldB && oldB !== oldA ? oldB : names[1]);
 const aName = $('#compare-a').value, bName = $('#compare-b').value;
 const a = records[aName], b = records[bName];
 if (!a || !b) return;
 const cards = (name, data, color) => `<section class="glass compare-person" style="--accent:${color}"><h3>${esc(name)}</h3><div class="metric-grid"><div><b>${fmt(data.total_offers)}</b><span>Total offers, 4 years</span></div><div><b>${fmt(data.unique_placed_students)}</b><span>Unique placed, 4 years</span></div><div><b>${esc(data.peak_year)}</b><span>Peak year by offers</span></div><div><b>${Number(data.offers_per_placed_student).toFixed(3)}</b><span>Offers per placed student</span></div></div></section>`;
 $('#compare-cards').innerHTML = cards(aName,a,'#4338ca') + cards(bName,b,'#e0457b');
 const series = [
  {name:aName + ' offers', color:'#4338ca', values:a.trend.map(item => item.total_offers)},
  {name:aName + ' unique placed', color:'#8b5cf6', values:a.trend.map(item => item.unique_placed_students)},
  {name:bName + ' offers', color:'#e0457b', values:b.trend.map(item => item.total_offers)},
  {name:bName + ' unique placed', color:'#f2766b', values:b.trend.map(item => item.unique_placed_students)}
 ];
 $('#compare-legend').innerHTML = series.map(item => `<span><i style="background:${item.color}"></i>${esc(item.name)}</span>`).join('');
 line($('#compare-trend'), series);
 const rows = Y.map((year,index) => [year,a.trend[index].total_offers,a.trend[index].unique_placed_students,b.trend[index].total_offers,b.trend[index].unique_placed_students]);
 $('#compare-table').innerHTML = `<thead><tr><th>Academic year</th><th colspan="2">${esc(aName)}</th><th colspan="2">${esc(bName)}</th></tr><tr><th></th><th class="r">Offers</th><th class="r">Unique placed</th><th class="r">Offers</th><th class="r">Unique placed</th></tr></thead><tbody>${rows.map(row => `<tr>${row.map((value,index) => `<td class="${index ? 'r' : ''}">${index ? fmt(value) : esc(value)}</td>`).join('')}</tr>`).join('')}</tbody>`;
}

function exportTable(tableId) {
 const table = document.getElementById(tableId);
 if (!table) return;
 const rows = [...table.querySelectorAll('tr')].map(row => [...row.querySelectorAll('th,td')].map(cell => '"' + cell.innerText.replace(/"/g, '""').replace(/\s+/g, ' ').trim() + '"').join(','));
 const blob = new Blob([rows.join('\r\n')], {type:'text/csv;charset=utf-8'});
 const url = URL.createObjectURL(blob), link = document.createElement('a');
 link.href = url; link.download = tableId + '.csv'; link.click(); URL.revokeObjectURL(url);
}

document.querySelectorAll('.tab-btn').forEach(button => button.onclick = () => setTab(button.dataset.tab));
document.querySelectorAll('.export-csv').forEach(button => button.onclick = () => exportTable(button.dataset.table));
document.querySelectorAll('.print-btn').forEach(button => button.onclick = () => window.print());
$('#compare-kind').onchange = () => renderComparison();
$('#compare-a').onchange = $('#compare-b').onchange = () => renderComparison();

async function loadDashboard() {
 try {
  const [chartsResponse, rankingsResponse, comparisonResponse] = await Promise.all([
   fetch('charts.json'), fetch('rankings.json'), fetch(apiUrl('/api/comparisons'))
  ]);
  if (!chartsResponse.ok || !rankingsResponse.ok || !comparisonResponse.ok) throw new Error('Unable to load PlacementPulse dashboard data.');
  const [charts, rankings, comparisons] = await Promise.all([chartsResponse.json(), rankingsResponse.json(), comparisonResponse.json()]);
  CHARTS = charts;
  COMPARISON = comparisons;
  RANKINGS = rankings;
  COMPANY_NAMES = Object.keys(rankings.company_profiles || {}).sort((a,b) => b.length-a.length);
  Y = charts.years;
  const params = new URLSearchParams(location.search);
  yr = params.has('year') && Y.includes(params.get('year')) ? Y.indexOf(params.get('year')) : -1;
  dp = Object.keys(charts.department_trends).includes(params.get('dept')) ? params.get('dept') : 'All';
  cohort = ['Loyal (4 Yrs)','Returning','New in 2025-26'].includes(params.get('cohort')) ? params.get('cohort') : 'All';
  reach = ['Campus-Wide','Multi-Branch','Single-Branch'].includes(params.get('reach')) ? params.get('reach') : 'All';
  activeTab = params.get('tab') === 'compare' ? 'compare' : 'overview';
  OFF = charts.year_totals.map(item => item.total_offers);
  UNI = charts.year_totals.map(item => item.unique_placed_students);
  D = {};
  Object.entries(charts.department_trends).forEach(([name, values]) => {
   D[name] = {
    offers: values.map(item => item.total_offers),
    unique: values.map(item => item.unique_placed_students)
   };
  });
  TOP_COMP = charts.top_companies || [];
  const kpis = charts.kpis;
  renderKpis([kpis.total_offers,kpis.unique_placed_students,kpis.distinct_companies,kpis.distinct_departments]);
  line($('#c1'),[
   {name:'Total offers',color:'#4338ca',values:OFF},
   {name:'Unique placed students',color:'#e0457b',values:UNI}
  ],{area:true});
  const departments = Object.keys(D);
  const active = new Set(['CSE','ECE','ISE','Mechanical','MBA'].filter(name => D[name]));
  $('#leg').innerHTML = departments.map((name,index) =>
   `<button class="lg ${active.has(name)?'':'off'}" style="--c:${DC[index%DC.length]}" data-n="${esc(name)}"><i></i>${esc(name)}</button>`
  ).join('');
  const drawDepartments = () => line($('#c2'), departments
   .filter(name => active.has(name))
   .map(name => ({name,color:DC[departments.indexOf(name)%DC.length],values:D[name].offers})));
  $('#leg').onclick = event => {
   const button = event.target.closest('.lg');
   if (!button) return;
   const name = button.dataset.n;
   active.has(name) ? active.delete(name) : active.add(name);
   button.classList.toggle('off', !active.has(name));
   if (!active.size) {
    active.add(name);
    button.classList.remove('off');
   }
   drawDepartments();
  };
  drawDepartments();
  const top = TOP_COMP.slice(0,7);
  const maxOffers = top.length ? top[0].total_offers : 1;
  $('#c3').innerHTML = top.map(company =>
   `<div class="br"><span>${esc(company.company)}</span><div class="t"><div class="f" style="width:${company.total_offers/maxOffers*100}%" data-tip="<b>${esc(company.company)}</b><br>${company.total_offers} offers">${company.total_offers}</div></div></div>`
  ).join('');
  renderDepartmentDonut();
  $('#yseg').innerHTML = ['All',...Y].map((year,index) =>
   `<button data-y="${index-1}" class="${index?'':'on'}">${esc(year)}</button>`
  ).join('');
  [...$('#yseg').children].forEach(button => button.classList.toggle('on', Number(button.dataset.y) === yr));
  $('#dsel').innerHTML = ['All',...departments].map(name =>
   `<option value="${esc(name)}">${name === 'All' ? 'All departments' : esc(name)}</option>`
  ).join('');
  $('#yseg').onclick = event => {
   const button = event.target.closest('button');
   if (!button) return;
   yr = Number(button.dataset.y);
   [...$('#yseg').children].forEach(child => child.classList.toggle('on', child === button));
   renderRankings();
   syncUrl();
  };
  $('#dsel').onchange = event => {
   dp = event.target.value === 'All' ? 'All' : event.target.value;
   renderRankings();
   syncUrl();
  };
  $('#dsel').value = dp;
  setupFilters();
  $('#compare-kind').dispatchEvent(new Event('change'));
  setTab(activeTab);
  renderRankings();
  const names = [...TOP_COMP.map(company => company.company),`${kpis.distinct_companies} recruiting companies`,`${kpis.distinct_departments} departments`,`${Y.length} academic years`];
  const ticker = names.map((name,index) => `<span style="--t:${DC[index%DC.length]}">${esc(name)}</span>`).join('');
  $('#trk').innerHTML = ticker + ticker;
 } catch (error) {
  console.error('Dashboard load error:', error);
  const message = 'Dashboard data unavailable. Open PlacementPulse through its Python server or Render URL.';
  ['#c1','#c2','#c3','#c4'].forEach(selector => {
   $(selector).textContent = message;
  });
  ['#t1','#t2'].forEach(selector => {
   $(selector).innerHTML = `<tbody><tr><td colspan="4">${esc(message)}</td></tr></tbody>`;
  });
  $('#kpis').querySelectorAll('.v').forEach(element => {
   element.classList.remove('sk');
   element.textContent = '-';
  });
 }
}

loadDashboard();
const observer = new IntersectionObserver(entries => entries.forEach(entry => {
 if (entry.isIntersecting) {
  const target = entry.target;
  target.classList.add('vis');
  observer.unobserve(target);
  setTimeout(() => target.classList.remove('rv','vis'), 1200);
 }
}), {threshold:.1});
document.querySelectorAll('.glass:not(.tool):not(.tbw),.wrap>h2:not(#rk)').forEach(element => {
 element.classList.add('rv');
 element.style.setProperty('--d',[...element.parentNode.children].indexOf(element)%4*.09+'s');
 observer.observe(element);
});

let promptIndex = 0, characterIndex = 0;
(function typePrompt() {
 const input = $('#q');
 if (input.value || document.activeElement === input) {
  setTimeout(typePrompt, 1500);
  return;
 }
 const prompt = QUESTIONS[promptIndex];
 characterIndex++;
 input.placeholder = prompt.slice(0, characterIndex) + '|';
 if (characterIndex >= prompt.length) {
  characterIndex = 0;
  promptIndex = (promptIndex + 1) % QUESTIONS.length;
  setTimeout(typePrompt, 2200);
  return;
 }
 setTimeout(typePrompt, 45);
})();
