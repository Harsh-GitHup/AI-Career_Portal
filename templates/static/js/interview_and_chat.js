function toggleChat() {
    const chat = document.getElementById('chatWindow');
    chat.classList.toggle('hidden');
}

async function sendChat() {
    const input = document.getElementById('chatInput');
    const msg = input.value.trim();
    if (!msg) return;

    const history = document.getElementById('chatHistory');
    const userMessage = document.createElement('div');
    userMessage.className = 'bg-indigo-600 text-white p-3 rounded-lg w-3/4 ml-auto text-right shadow-md mb-3';
    userMessage.textContent = msg;
    history.appendChild(userMessage);
    input.value = '';
    history.scrollTop = history.scrollHeight;

    try {
        const res = await csrfFetch(`${API_BASE_URL}/chatbot/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message: msg })
        });
        const data = await res.json();
        const assistantMessage = document.createElement('div');
        assistantMessage.className = 'bg-white p-3 rounded-lg border border-gray-100 w-3/4 shadow-md mb-3 text-gray-800 leading-relaxed';
        assistantMessage.textContent = res.ok ? (data.response || 'No response received.') : (data.error || data.detail || 'Unable to get a response.');
        history.appendChild(assistantMessage);
        history.scrollTop = history.scrollHeight;
    } catch (e) {
        console.error('sendChat error:', e);
        const errorMessage = document.createElement('div');
        errorMessage.className = 'bg-red-50 text-red-500 p-3 rounded-lg border w-3/4 shadow-sm mb-3';
        errorMessage.textContent = 'Error fetching response.';
        history.appendChild(errorMessage);
        history.scrollTop = history.scrollHeight;
    }
}

function googleTranslateElementInit() {
    new google.translate.TranslateElement({
        pageLanguage: 'en',
        includedLanguages: 'hi,en',
        autoDisplay: false
    }, 'google_translate_element');

    const observer = new MutationObserver((mutations, obs) => {
        const selectField = document.querySelector('.goog-te-combo');
        if (selectField) {
            if (!selectField.id) selectField.id = 'google_translate_select';
            if (!selectField.name) selectField.name = 'google_translate_select';
            if (!selectField.getAttribute('aria-label')) {
                selectField.setAttribute('aria-label', 'Language Translate Widget');
            }
            obs.disconnect();
        }
    });
    observer.observe(document.getElementById('google_translate_element'), { childList: true, subtree: true });
}

function changeLanguage(langCode) {
    const selectField = document.querySelector('.goog-te-combo');
    if (selectField) {
        selectField.value = langCode;
        selectField.dispatchEvent(new Event('change', { bubbles: true, cancelable: true }));

        if (langCode === 'en') {
            document.getElementById('lang-en').classList.add('bg-white', 'shadow-sm', 'text-indigo-600');
            document.getElementById('lang-en').classList.remove('text-slate-500', 'hover:text-slate-700');
            document.getElementById('lang-hi').classList.add('text-slate-500', 'hover:text-slate-700');
            document.getElementById('lang-hi').classList.remove('bg-white', 'shadow-sm', 'text-indigo-600');
        } else {
            document.getElementById('lang-hi').classList.add('bg-white', 'shadow-sm', 'text-indigo-600');
            document.getElementById('lang-hi').classList.remove('text-slate-500', 'hover:text-slate-700');
            document.getElementById('lang-en').classList.add('text-slate-500', 'hover:text-slate-700');
            document.getElementById('lang-en').classList.remove('bg-white', 'shadow-sm', 'text-indigo-600');
        }
    }
}

let recognition = null;
let isRecording = false;
let currentRecordingIdx = -1;

if ('webkitSpeechRecognition' in window) {
    recognition = new webkitSpeechRecognition();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = 'en-US';

    recognition.onresult = (event) => {
        if (currentRecordingIdx !== -1) {
            const transcriptEl = document.getElementById(`transcript-${currentRecordingIdx}`);
            let total = '';
            for (let i = 0; i < event.results.length; i++) {
                total += event.results[i][0].transcript;
            }
            transcriptEl.value = total;
        }
    };

    recognition.onerror = (e) => {
        console.error('Speech Recognition Error:', e);
        showToast('Microphone error. Please allow microphone permissions.', 'error');
        stopRecording();
    };

    recognition.onend = () => {
        if (isRecording) {
            stopRecording();
        }
    };
}

function toggleRecording(idx) {
    if (!recognition) {
        showToast('Your browser does not support voice recording (Try Chrome).', 'error');
        return;
    }

    if (isRecording) {
        if (currentRecordingIdx === idx) {
            stopRecording();
        } else {
            stopRecording();
            setTimeout(() => startRecording(idx), 200);
        }
    } else {
        startRecording(idx);
    }
}

function startRecording(idx) {
    currentRecordingIdx = idx;
    isRecording = true;

    const icon = document.getElementById(`icon-record-${idx}`);
    const text = document.getElementById(`text-record-${idx}`);
    const btn = document.getElementById(`btn-record-${idx}`);

    btn.classList.add('bg-rose-100', 'text-rose-600', 'border-rose-300', 'animate-pulse');
    icon.classList.remove('fa-microphone');
    icon.classList.add('fa-stop');
    text.innerText = 'Stop Recording';

    const transcriptEl = document.getElementById(`transcript-${idx}`);
    if (transcriptEl.value === '') {
        transcriptEl.placeholder = 'Listening... Speak your answer.';
    }
    const feedbackContainer = document.getElementById(`feedback-container-${idx}`);
    feedbackContainer.classList.add('hidden');
    feedbackContainer.classList.remove('bg-emerald-50', 'text-emerald-800', 'border', 'border-emerald-100', 'bg-rose-50', 'text-rose-800');

    try {
        recognition.start();
    } catch (e) {
        console.error('Failed to start speech recognition:', e);
        showToast('Could not start microphone recording. Please try again.', 'error');
        stopRecording();
    }
}

function stopRecording() {
    if (currentRecordingIdx === -1) return;
    const idx = currentRecordingIdx;
    isRecording = false;
    currentRecordingIdx = -1;

    const icon = document.getElementById(`icon-record-${idx}`);
    const text = document.getElementById(`text-record-${idx}`);
    const btn = document.getElementById(`btn-record-${idx}`);

    btn.classList.remove('bg-rose-100', 'text-rose-600', 'border-rose-300', 'animate-pulse');
    icon.classList.remove('fa-stop');
    icon.classList.add('fa-microphone');
    text.innerText = 'Record Answer';

    try {
        recognition.stop();
    } catch (e) {
        console.error('Failed to stop speech recognition:', e);
    }

    const transcriptEl = document.getElementById(`transcript-${idx}`);
    if (transcriptEl) {
        transcriptEl.placeholder = "Type your answer here or click 'Record Answer' to use your microphone...";
    }
}

async function submitInterviewAnswer(idx, question, analysisId = null) {
    if (isRecording) stopRecording();

    question = decodeURIComponent(question);

    const answer = document.getElementById(`transcript-${idx}`).value.trim();
    if (!answer || answer.includes('Listening...')) {
        showToast('Please record a valid answer first.', 'error');
        return;
    }

    const feedbackContainer = document.getElementById(`feedback-container-${idx}`);
    feedbackContainer.classList.remove('hidden');
    feedbackContainer.innerHTML = '<i class="fa-solid fa-spinner fa-spin text-indigo-500 mr-2"></i> Analyzing your response...';

    try {
        const payload = { question, answer };
        if (analysisId) payload.analysis_id = analysisId;

        const res = await csrfFetch(`${API_BASE_URL}/interview-evaluate/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();

        if (res.ok) {
            feedbackContainer.classList.add('bg-emerald-50', 'text-emerald-800', 'border', 'border-emerald-100');
            let formattedFeedback = escapeHtml(data.feedback || 'No feedback received.').replace(/\n/g, '<br/>');
            formattedFeedback = formattedFeedback.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
            feedbackContainer.innerHTML = `<i class="fa-solid fa-square-poll-vertical text-emerald-600 text-lg mb-2"></i><br/>${formattedFeedback}`;
        } else {
            feedbackContainer.classList.add('bg-rose-50', 'text-rose-800');
            feedbackContainer.innerHTML = `<i class="fa-solid fa-triangle-exclamation"></i> ${escapeHtml(data.error || data.detail || 'Unable to evaluate answer.')}`;
        }
    } catch (e) {
        console.error(e);
        feedbackContainer.classList.add('bg-rose-50', 'text-rose-800');
        feedbackContainer.textContent = 'Network error connecting to AI.';
    }
}
