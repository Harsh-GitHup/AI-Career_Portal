let resumeAnalysisHistory = [];

async function renderPDF(source) {
    document.getElementById('resumePlaceholder').classList.add('hidden');
    const canvasWrapper = document.getElementById('resumePreviewCanvasWrapper');
    if (!canvasWrapper) return;
    canvasWrapper.classList.remove('hidden');
    canvasWrapper.innerHTML = '<div class="text-white animate-pulse"><i class="fa-solid fa-spinner fa-spin mr-2"></i> Rendering PDF...</div>';

    try {
        pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.4.120/pdf.worker.min.js';

        const loadingTask = typeof source === 'string'
            ? pdfjsLib.getDocument(source)
            : pdfjsLib.getDocument({ data: source });

        const pdf = await loadingTask.promise;
        canvasWrapper.innerHTML = '';

        for (let pageNum = 1; pageNum <= pdf.numPages; pageNum++) {
            const page = await pdf.getPage(pageNum);
            const containerWidth = document.getElementById('resumePreviewContainer').clientWidth || 400;
            const unscaledViewport = page.getViewport({ scale: 1.0 });
            const scale = (containerWidth - 40) / unscaledViewport.width;
            const viewport = page.getViewport({ scale: scale > 1.5 ? 1.5 : scale });

            const canvas = document.createElement('canvas');
            const context = canvas.getContext('2d');

            const outputScale = window.devicePixelRatio || 1;
            canvas.width = Math.floor(viewport.width * outputScale);
            canvas.height = Math.floor(viewport.height * outputScale);
            canvas.style.width = `${Math.floor(viewport.width)}px`;
            canvas.style.height = `${Math.floor(viewport.height)}px`;
            canvas.className = 'rounded-lg shadow-md bg-white mb-4';

            const transform = outputScale !== 1
                ? [outputScale, 0, 0, outputScale, 0, 0]
                : null;

            await page.render({
                canvasContext: context,
                transform,
                viewport
            }).promise;
            canvasWrapper.appendChild(canvas);
        }
    } catch (err) {
        console.error('Error rendering PDF', err);
        canvasWrapper.innerHTML = '<div class="text-rose-400">Failed to render PDF preview.</div>';
    }
}

function formatStructuredEntry(entry) {
    if (typeof entry === 'string') {
        return escapeHtml(entry);
    }
    if (!entry || typeof entry !== 'object') {
        return '';
    }
    const title = escapeHtml(entry.title || 'Untitled');
    const sub = escapeHtml(entry.tech_stack || entry.company || '');
    const duration = escapeHtml(entry.duration || '');
    const desc = escapeHtml(entry.description || '');
    const meta = [sub, duration].filter(Boolean).join(' • ');
    return `<div class="p-3 bg-slate-50 rounded-lg border border-slate-100">
        <div class="font-semibold text-slate-800">${title}</div>
        ${meta ? `<div class="text-xs text-indigo-600 mt-0.5">${meta}</div>` : ''}
        ${desc ? `<p class="text-xs text-slate-600 mt-1">${desc}</p>` : ''}
    </div>`;
}

function populateDashboard(profile) {
    if (profile.profile_id !== undefined) {
        currentProfileId = profile.profile_id;
    } else if (profile.id !== undefined) {
        currentProfileId = profile.id;
    }

    const existingAccountName = localStorage.getItem('username');
    if (!currentUserId || !existingAccountName) {
        document.getElementById('page-title').innerText = `Welcome, ${profile.full_name || existingAccountName || 'Student'}`;
    }

    document.getElementById('targetRole').innerText = profile.target_role || 'Not Set';
    document.getElementById('targetSub').innerText = profile.target_role
        ? "Analysis complete! We've successfully mapped your skills against industry benchmarks for this role."
        : 'Upload your resume to let our AI extract validated skills and match you with industry benchmarks.';
    document.getElementById('readinessScore').innerText = `${profile.readiness_score || 0}%`;

    const tbody = document.getElementById('skillsTableBody');
    if ((profile.current_skills && profile.current_skills.length > 0) || (profile.skill_gaps && profile.skill_gaps.length > 0)) {
        const skillRows = [];
        (profile.current_skills || []).forEach(skill => {
            skillRows.push(`<tr><td class="py-4 px-6">${escapeHtml(skill)}</td><td class="py-4 px-6"><span class="px-2.5 py-1 text-xs rounded-full bg-emerald-100 text-emerald-700">Proficient</span></td><td class="py-4 px-6">Ready</td></tr>`);
        });
        (profile.skill_gaps || []).forEach(gap => {
            skillRows.push(`
                <tr>
                    <td class="py-4 px-6 font-medium text-gray-900">${escapeHtml(gap)}</td>
                    <td class="py-4 px-6"><span class="px-2.5 py-1 text-xs rounded-full bg-rose-100 text-rose-700">Missing</span></td>
                    <td class="py-4 px-6">
                        <button type="button" onclick="searchOpportunity('${encodeInlineValue(gap)}')" class="text-indigo-600 hover:text-indigo-800 font-semibold underline text-sm transition-colors">
                            Find ${escapeHtml(gap)} Courses &rarr;
                        </button>
                    </td>
                </tr>`);
        });
        tbody.innerHTML = skillRows.join('');
    } else {
        tbody.innerHTML = '<tr><td colspan="3" class="py-12 px-6 text-center text-slate-400 bg-slate-50/30"><i class="fa-solid fa-microchip text-4xl mb-4 text-slate-300 block"></i>Upload resume to view AI analysis</td></tr>';
    }

    const tipsList = document.getElementById('resumeTipsContainer');
    if (profile.resume_improvements && profile.resume_improvements.length > 0) {
        tipsList.innerHTML = profile.resume_improvements.map(tip =>
            `<li class="p-4 bg-indigo-50 border-l-4 border-indigo-500 text-sm text-indigo-900 rounded-r-lg font-medium shadow-sm">${escapeHtml(tip)}</li>`
        ).join('');
    } else {
        tipsList.innerHTML = '<li class="p-4 bg-gray-50 rounded-lg text-sm text-gray-700 border-l-4 border-indigo-500">Upload a resume to generate specific formatting and quantitative metric improvements.</li>';
    }

    const structuredContainer = document.getElementById('structuredResumeSummary');
    if (structuredContainer) {
        const blocks = [];
        if (profile.candidate_name) {
            blocks.push(`<div class="p-3 bg-indigo-50/60 rounded-lg border border-indigo-100 flex items-center justify-between"><span class="text-xs font-bold text-indigo-500 uppercase tracking-wider">Candidate Name</span><span class="font-semibold text-slate-800">${escapeHtml(profile.candidate_name)}</span></div>`);
        }
        const academics = profile.academic_records || profile.academics || [];
        if (academics.length > 0) {
            blocks.push(`<div><div class="text-xs font-bold text-slate-400 uppercase mb-1.5">Education</div>${academics.map(a => `<div class="p-2.5 bg-slate-50 rounded-lg mb-1.5"><span class="font-semibold text-slate-800">${escapeHtml(a.degree || 'Degree')}</span> &mdash; ${escapeHtml(a.institution || 'Institution')} (${escapeHtml(a.graduation_year || '')}${a.cgpa ? `, CGPA ${escapeHtml(a.cgpa)}` : ''})</div>`).join('')}</div>`);
        }
        if (profile.projects && profile.projects.length > 0) {
            blocks.push(`<div><div class="text-xs font-bold text-slate-400 uppercase mb-1.5">Projects (${profile.projects.length})</div><div class="space-y-1.5">${profile.projects.map(formatStructuredEntry).join('')}</div></div>`);
        }
        if (profile.experience && profile.experience.length > 0) {
            blocks.push(`<div><div class="text-xs font-bold text-slate-400 uppercase mb-1.5">Experience (${profile.experience.length})</div><div class="space-y-1.5">${profile.experience.map(formatStructuredEntry).join('')}</div></div>`);
        }
        structuredContainer.innerHTML = blocks.length > 0
            ? blocks.join('')
            : '<p class="text-slate-400">No structured projects, experience, or education extracted yet.</p>';
    }

    fetchCareerPaths(profile.current_skills || profile.extracted_skills || []);
    fetchRecommendedCourses(profile.recommended_courses || []);

    const interviewContainer = document.getElementById('interviewQuestionsContainer');
    if (profile.interview_questions && profile.interview_questions.length > 0) {
        const questionCards = profile.interview_questions.map((q, idx) => {
            const encodedQ = encodeInlineValue(q);
            let savedFeedbackHtml = '';
            if (profile.interview_feedbacks && profile.interview_feedbacks[q]) {
                const savedData = profile.interview_feedbacks[q];
                const formattedFeedback = escapeHtml(savedData.feedback).replaceAll(/\n/g, '<br/>').replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
                savedFeedbackHtml = `
                    <div class="mt-4 p-4 rounded-xl text-sm font-medium leading-relaxed bg-emerald-50 text-emerald-800 border border-emerald-100">
                        <div class="mb-3 p-3 bg-white/50 rounded-lg italic text-gray-700"><strong>Your Answer:</strong> ${escapeHtml(savedData.answer)}</div>
                        <i class="fa-solid fa-square-poll-vertical text-emerald-600 text-lg mb-2"></i><br/>${formattedFeedback}
                    </div>
                `;
            }

            return `
                <div class="p-5 bg-white border border-gray-100 shadow-sm rounded-xl hover:shadow-md transition-shadow">
                    <span class="text-xs font-bold text-indigo-500 uppercase tracking-wider mb-2 block">Question ${idx + 1}</span>
                    <p class="text-sm font-semibold text-gray-800 mb-4">${escapeHtml(q)}</p>
                    ${savedFeedbackHtml ? savedFeedbackHtml : `
                    <div class="flex flex-col space-y-3">
                        <button type="button" id="btn-record-${idx}" onclick="toggleRecording(${idx})" class="w-fit bg-slate-50 hover:bg-rose-50 text-slate-600 hover:text-rose-600 border border-slate-200 hover:border-rose-200 px-4 py-2 rounded-lg text-xs font-bold transition-all flex items-center shadow-sm">
                            <i id="icon-record-${idx}" class="fa-solid fa-microphone mr-2"></i>
                            <span id="text-record-${idx}">Record Answer</span>
                        </button>
                        <div id="transcript-container-${idx}" class="bg-indigo-50/50 p-4 rounded-xl border border-indigo-100 relative">
                            <textarea id="transcript-${idx}" rows="3" placeholder="Type your answer here or click 'Record Answer' to use your microphone..." class="w-full text-sm text-slate-700 bg-white border border-indigo-200 rounded-lg p-3 mb-3 focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none resize-y shadow-sm"></textarea>
                            <button type="button" onclick="submitInterviewAnswer(${idx}, '${encodedQ}')" class="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold px-4 py-2 rounded-lg shadow-md transition-colors w-fit flex items-center">
                                <i class="fa-solid fa-robot mr-2"></i> Evaluate
                            </button>
                        </div>
                        <div id="feedback-container-${idx}" class="hidden p-4 rounded-xl text-sm font-medium leading-relaxed"></div>
                    </div>`}
                </div>`;
        });
        interviewContainer.innerHTML = questionCards.join('');
    } else {
        interviewContainer.innerHTML = '<div class="p-4 bg-gray-50 rounded-lg text-sm text-gray-700 border-l-4 border-indigo-500">Upload your resume to formulate custom technical questions.</div>';
    }
}

async function fetchCareerPaths(skills = []) {
    const container = document.getElementById('careerPathsContainer');
    if (!container) return;
    try {
        let url = `${API_BASE_URL}/career-paths/`;
        if (!currentUserId && Array.isArray(skills) && skills.length > 0) {
            url += `?skills=${encodeURIComponent(skills.join(','))}`;
        }
        const res = await fetch(url, { credentials: 'include' });
        if (!res.ok) return;
        const paths = await res.json();
        if (!Array.isArray(paths) || paths.length === 0) {
            container.innerHTML = '<p class="text-slate-400">No career roles seeded yet.</p>';
            return;
        }
        container.innerHTML = paths.slice(0, 4).map(role => `
            <div class="p-3 bg-slate-50 rounded-lg border border-slate-100">
                <div class="flex justify-between items-center font-semibold text-slate-800">
                    <span>${escapeHtml(role.title)}</span>
                    <span class="text-xs px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700">${role.match_score || 0}% match</span>
                </div>
                ${(role.missing_skills || []).length > 0 ? `<div class="text-xs text-rose-600 mt-1">Gaps: ${escapeHtml(role.missing_skills.slice(0, 4).join(', '))}</div>` : '<div class="text-xs text-emerald-600 mt-1">All core skills matched</div>'}
            </div>
        `).join('');
    } catch (e) {
        console.warn('fetchCareerPaths error:', e);
    }
}

async function fetchRecommendedCourses(inlineCourses = [], skillFilter = '') {
    const container = document.getElementById('recommendedCoursesContainer');
    if (!container) return;
    try {
        let url = `${API_BASE_URL}/courses/`;
        if (skillFilter) {
            url += `?skill=${encodeURIComponent(skillFilter)}`;
        } else if (currentUserId) {
            url += '?gaps_only=true';
        }
        const res = await fetch(url, { credentials: 'include' });
        const payload = res.ok ? await res.json() : [];
        const dbCourses = Array.isArray(payload) ? payload : (payload.results || []);
        const combined = dbCourses.length > 0 ? dbCourses : inlineCourses;
        if (!combined || combined.length === 0) {
            container.innerHTML = '<p class="text-slate-400">Upload a resume to load personalized gap courses.</p>';
            return;
        }
        container.innerHTML = combined.slice(0, 5).map(c => {
            const title = escapeHtml(c.course_title || c.title || 'Recommended Course');
            const provider = escapeHtml(c.provider || c.skill_name || 'Course');
            const link = safeExternalUrl(c.url);
            return `<div class="p-3 bg-indigo-50/50 rounded-lg border border-indigo-100 flex items-center justify-between gap-3">
                <div>
                    <div class="font-semibold text-slate-800">${title}</div>
                    <div class="text-xs text-indigo-600">${provider}</div>
                </div>
                ${link !== '#' ? `<a href="${link}" target="_blank" rel="noopener noreferrer" class="text-xs font-bold text-indigo-700 underline shrink-0">Explore &rarr;</a>` : ''}
            </div>`;
        }).join('');
    } catch (e) {
        console.warn('fetchRecommendedCourses error:', e);
    }
}

async function uploadResume() {
    const input = document.getElementById('resumeInput');
    if (!input.files || input.files.length === 0) return;

    const btn = document.getElementById('uploadBtn');
    const originalText = btn.innerHTML;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i><span class="hidden md:inline">Analyzing...</span>';
    btn.disabled = true;

    const formData = new FormData();
    formData.append('resume', input.files[0]);

    const reader = new FileReader();
    reader.onload = async function (e) {
        renderPDF(e.target.result);
    };
    reader.readAsArrayBuffer(input.files[0]);

    try {
        const response = await csrfFetch(`${API_BASE_URL}/upload-resume/`, {
            method: 'POST',
            body: formData
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || data.detail || 'Failed to process resume.');

        const isGuestUpload = data.profile_id === null || data.persisted === false;
        if (isGuestUpload) {
            showToast('Resume analyzed! Log in to save your analysis history and recommendations.', 'info');
        } else {
            showToast('Resume analyzed successfully!', 'success');
        }

        populateDashboard(data);
        if (currentUserId && !isGuestUpload) {
            fetchRecommendations();
        }
    } catch (err) {
        console.error('Upload error:', err);
        showToast(`Upload Exception: ${err.message}`, 'error');
    } finally {
        btn.innerHTML = originalText;
        btn.disabled = false;
    }
}

async function fetchResumeHistory() {
    const container = document.getElementById('historyContainer');
    if (!currentUserId) {
        container.innerHTML = '<p class="text-sm text-gray-500 bg-white p-6 rounded-2xl border border-gray-100 text-center">Please login to view your resume analysis history.</p>';
        return;
    }
    try {
        const res = await fetch(`${API_BASE_URL}/resume-history/`, {
            credentials: 'include'
        });
        if (!res.ok) throw new Error('Failed to fetch history');
        const responseData = await res.json();
        const data = responseData.results || responseData;

        if (!Array.isArray(data) || data.length === 0) {
            resumeAnalysisHistory = [];
            container.innerHTML = '<p class="text-sm text-gray-500 bg-white p-6 rounded-2xl border border-gray-100 text-center">No history found. Upload a resume to see your analysis timeline here.</p>';
            return;
        }

        resumeAnalysisHistory = data;
        container.className = 'grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6';

        const cards = data.map((item, historyIdx) => {
            const scoreColor = item.readiness_score >= 70 ? 'text-emerald-500' : item.readiness_score >= 40 ? 'text-amber-500' : 'text-rose-500';
            const previewSkillsHtml = (item.current_skills || []).slice(0, 3).map(s => `<span class="px-2 py-1 bg-indigo-50 text-indigo-600 text-xs rounded-md inline-block">${escapeHtml(s)}</span>`).join('');
            const candidateNameHtml = item.candidate_name
                ? `<p class="text-xs font-semibold text-slate-600 mb-3"><i class="fa-regular fa-user mr-1 text-indigo-400"></i>${escapeHtml(item.candidate_name)}</p>`
                : '';

            return `
                <div class="bg-white p-6 rounded-2xl border border-indigo-100 shadow-sm hover:shadow-md transition-all flex flex-col h-full">
                    <div class="flex justify-between items-start mb-4">
                        <span class="text-xs font-bold text-indigo-600 bg-indigo-50 px-3 py-1 rounded-full"><i class="fa-solid fa-bullseye mr-1"></i> ${escapeHtml(item.target_role || 'General')}</span>
                        <span class="text-xs font-medium text-slate-400">${formatDate(item.created_at)}</span>
                    </div>
                    ${candidateNameHtml}
                    <div class="flex items-center justify-between mb-4">
                        <span class="text-3xl font-black ${scoreColor}">${item.readiness_score}%</span>
                        <span class="text-[10px] font-bold text-slate-400 uppercase tracking-widest">Score</span>
                    </div>
                    <div class="mb-4 flex-grow">
                        <p class="text-xs text-slate-500 mb-2 font-medium">Top Skills Detected:</p>
                        <div class="flex flex-wrap items-center gap-2">
                            ${previewSkillsHtml || '<span class="text-xs text-slate-400">None detected</span>'}
                            ${(item.current_skills || []).length > 3 ? `<span class="text-xs font-bold text-indigo-400 ml-1">+${item.current_skills.length - 3} more</span>` : ''}
                        </div>
                    </div>
                    <button type="button" onclick="openAnalysisModal(${historyIdx})" class="w-full bg-indigo-50 hover:bg-indigo-100 text-indigo-700 text-sm font-bold py-3 rounded-xl transition-colors mt-auto flex items-center justify-center">
                        View Full Analysis <i class="fa-solid fa-arrow-right ml-2"></i>
                    </button>
                </div>
            `;
        });
        container.innerHTML = cards.join('');

        await fetchCoverLetterHistory();
    } catch (e) {
        console.error('fetchResumeHistory error:', e);
        container.className = 'space-y-4';
        container.innerHTML = '<p class="text-sm text-red-500 bg-white p-6 rounded-2xl border border-red-100 text-center">Servers are currently offline or unavailable. Error loading history.</p>';
    }
}

function openAnalysisModal(historyIdx) {
    if (!resumeAnalysisHistory[historyIdx]) return;

    const item = resumeAnalysisHistory[historyIdx];
    const date = formatDate(item.created_at, true);
    const scoreColor = item.readiness_score >= 70 ? 'text-emerald-500' : item.readiness_score >= 40 ? 'text-amber-500' : 'text-rose-500';

    const currentSkillsHtml = (item.current_skills || []).map(s => `<span class="px-2 py-1 bg-indigo-50 text-indigo-600 text-xs rounded-md mr-2 mb-2 inline-block">${escapeHtml(s)}</span>`).join('');
    const gapSkillsHtml = (item.skill_gaps || []).map(s => `<span class="px-2 py-1 bg-rose-50 text-rose-600 text-xs rounded-md mr-2 mb-2 inline-block">${escapeHtml(s)}</span>`).join('');

    const skillGapTableRows = (item.skill_gaps || []).map(gap => `
        <tr>
            <td class="py-4 px-6 font-medium text-gray-900">${escapeHtml(gap)}</td>
            <td class="py-4 px-6"><span class="px-2.5 py-1 text-xs rounded-full bg-rose-100 text-rose-700">Missing</span></td>
            <td class="py-4 px-6">
                <button type="button" onclick="searchOpportunity('${encodeInlineValue(gap)}'); closeAnalysisModal();" class="text-indigo-600 hover:text-indigo-800 font-semibold underline text-sm transition-colors">
                    Find ${escapeHtml(gap)} Courses &rarr;
                </button>
            </td>
        </tr>`).join('');

    const skillGapSection = skillGapTableRows ? `
        <div class="mt-8 pt-6 border-t border-gray-100">
            <h5 class="text-lg font-bold text-slate-900 mb-4 flex items-center"><div class="bg-blue-50 text-blue-600 p-1.5 rounded-lg mr-3 text-sm"><i class="fa-solid fa-chart-line"></i></div> Skill Gap Analysis</h5>
            <div class="overflow-x-auto">
                <table class="w-full text-left text-sm text-gray-600">
                    <thead class="bg-gray-50 text-gray-700 uppercase text-[10px] tracking-wider font-bold">
                        <tr>
                            <th class="py-3 px-6 rounded-tl-lg">Skill Requirement</th>
                            <th class="py-3 px-6">Level</th>
                            <th class="py-3 px-6 rounded-tr-lg">Recommendation</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-gray-50">
                        ${skillGapTableRows}
                    </tbody>
                </table>
            </div>
        </div>
    ` : '';

    const improvementsHtml = (item.resume_improvements || []).map(tip =>
        `<li class="p-4 bg-indigo-50 border-l-4 border-indigo-500 text-sm text-indigo-900 rounded-r-lg font-medium shadow-sm mb-2">${escapeHtml(tip)}</li>`
    ).join('');
    const improvementsSection = improvementsHtml ? `
        <div class="mt-8 pt-6 border-t border-gray-100">
            <h5 class="text-lg font-bold text-slate-900 mb-4">Resume Presentation Optimizations</h5>
            <ul class="space-y-3">
                ${improvementsHtml}
            </ul>
        </div>
    ` : '';

    const interviewHtml = (item.interview_questions || []).map((q, idx) => {
        const encodedQ = encodeInlineValue(q);
        const uId = `hist-${historyIdx}-${idx}`;

        let savedFeedbackHtml = '';
        if (item.interview_feedbacks && item.interview_feedbacks[q]) {
            const savedData = item.interview_feedbacks[q];
            const formattedFeedback = escapeHtml(savedData.feedback).replaceAll(/\n/g, '<br/>').replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
            savedFeedbackHtml = `
                <div class="mt-4 p-4 rounded-xl text-sm font-medium leading-relaxed bg-emerald-50 text-emerald-800 border border-emerald-100">
                    <div class="mb-3 p-3 bg-white/50 rounded-lg italic text-gray-700"><strong>Your Answer:</strong> ${escapeHtml(savedData.answer)}</div>
                    <i class="fa-solid fa-square-poll-vertical text-emerald-600 text-lg mb-2"></i><br/>${formattedFeedback}
                </div>
            `;
        }

        return `
            <div class="p-5 bg-white border border-gray-100 shadow-sm rounded-xl hover:shadow-md transition-shadow mb-4">
                <span class="text-xs font-bold text-indigo-500 uppercase tracking-wider mb-2 block">Question ${idx + 1}</span>
                <p class="text-sm font-semibold text-gray-800 mb-4">${escapeHtml(q)}</p>
                ${savedFeedbackHtml ? savedFeedbackHtml : `
                <div class="flex flex-col space-y-3">
                    <button type="button" id="btn-record-${uId}" onclick="toggleRecording('${uId}')" class="w-fit bg-slate-50 hover:bg-rose-50 text-slate-600 hover:text-rose-600 border border-slate-200 hover:border-rose-200 px-4 py-2 rounded-lg text-xs font-bold transition-all flex items-center shadow-sm">
                        <i id="icon-record-${uId}" class="fa-solid fa-microphone mr-2"></i>
                        <span id="text-record-${uId}">Record Answer</span>
                    </button>
                    <div id="transcript-container-${uId}" class="bg-indigo-50/50 p-4 rounded-xl border border-indigo-100 relative">
                        <textarea id="transcript-${uId}" rows="3" placeholder="Type your answer here or click 'Record Answer' to use your microphone..." class="w-full text-sm text-slate-700 bg-white border border-indigo-200 rounded-lg p-3 mb-3 focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none resize-y shadow-sm"></textarea>
                        <button type="button" onclick="submitInterviewAnswer('${uId}', '${encodedQ}', ${item.id})" class="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold px-4 py-2 rounded-lg shadow-md transition-colors w-fit flex items-center">
                            <i class="fa-solid fa-robot mr-2"></i> Evaluate
                        </button>
                    </div>
                    <div id="feedback-container-${uId}" class="hidden p-4 rounded-xl text-sm font-medium leading-relaxed"></div>
                </div>`}
            </div>`;
    }).join('');
    const interviewSection = interviewHtml ? `
        <div class="mt-8 pt-6 border-t border-gray-100">
            <h5 class="text-lg font-bold text-slate-900 mb-4">Tailored Mock Interview Questions</h5>
            <div>${interviewHtml}</div>
        </div>
    ` : '';

    const structuredHistoryBlocks = [];
    if (item.projects && item.projects.length > 0) {
        structuredHistoryBlocks.push(`
            <div class="mt-8 pt-6 border-t border-gray-100">
                <h5 class="text-lg font-bold text-slate-900 mb-4">Extracted Projects (${item.projects.length})</h5>
                <div class="space-y-3">${item.projects.map(formatStructuredEntry).join('')}</div>
            </div>`);
    }
    if (item.experience && item.experience.length > 0) {
        structuredHistoryBlocks.push(`
            <div class="mt-8 pt-6 border-t border-gray-100">
                <h5 class="text-lg font-bold text-slate-900 mb-4">Work Experience (${item.experience.length})</h5>
                <div class="space-y-3">${item.experience.map(formatStructuredEntry).join('')}</div>
            </div>`);
    }

    const resumeFileUrl = item.resume_file_url ? resolveMediaUrl(item.resume_file_url) : '#';
    const candidateNameRow = item.candidate_name
        ? `<p class="text-sm font-semibold text-indigo-600 mt-1"><i class="fa-regular fa-user mr-1.5"></i>${escapeHtml(item.candidate_name)}</p>`
        : '';

    const contentHtml = `
        <div class="flex flex-col md:flex-row justify-between items-start mb-6 border-b border-gray-50 pb-6">
            <div>
                <h4 class="text-2xl font-extrabold text-slate-900">${escapeHtml(item.target_role || 'Target Role Not Set')}</h4>
                ${candidateNameRow}
                <p class="text-sm text-slate-500 mt-2"><i class="fa-regular fa-calendar mr-2"></i> Analyzed on: ${date}</p>
            </div>
            <div class="flex flex-col items-end mt-4 md:mt-0">
                <span class="text-4xl font-black ${scoreColor}">${item.readiness_score}%</span>
                <span class="text-xs font-bold text-slate-400 uppercase tracking-widest mt-1">Score</span>
            </div>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-8">
            <div>
                <h5 class="text-sm font-bold text-slate-700 mb-3"><i class="fa-solid fa-check text-emerald-500 mr-2"></i> Current Skills</h5>
                <div class="flex flex-wrap">${currentSkillsHtml || '<span class="text-sm text-slate-400">None detected</span>'}</div>
            </div>
            <div>
                <h5 class="text-sm font-bold text-slate-700 mb-3"><i class="fa-solid fa-xmark text-rose-500 mr-2"></i> Skill Gaps</h5>
                <div class="flex flex-wrap">${gapSkillsHtml || '<span class="text-sm text-slate-400">None detected</span>'}</div>
            </div>
        </div>

        ${structuredHistoryBlocks.join('')}
        ${improvementsSection}
        ${skillGapSection}
        ${interviewSection}

        ${resumeFileUrl !== '#' ? `
        <div class="mt-8 pt-6 border-t border-gray-50 flex justify-between items-center">
            <span class="text-sm font-bold text-slate-500 uppercase tracking-widest"><i class="fa-solid fa-paperclip mr-2"></i> Original Document</span>
            <a href="${resumeFileUrl}" target="_blank" rel="noopener noreferrer" class="text-sm font-bold text-indigo-600 hover:text-indigo-800 bg-indigo-50 hover:bg-indigo-100 px-4 py-2 rounded-lg transition-colors flex items-center shadow-sm">
                View PDF <i class="fa-solid fa-arrow-up-right-from-square ml-2"></i>
            </a>
        </div>` : ''}
    `;

    document.getElementById('analysisModalContent').innerHTML = contentHtml;
    document.getElementById('analysisModal').classList.remove('hidden');
}

function closeAnalysisModal() {
    document.getElementById('analysisModal').classList.add('hidden');
}

async function fetchCoverLetterHistory() {
    const container = document.getElementById('coverLetterHistoryContainer');
    try {
        const res = await fetch(`${API_BASE_URL}/cover-letter-history/`, {
            credentials: 'include'
        });
        if (!res.ok) throw new Error('Failed to fetch cover letter history');
        const responseData = await res.json();
        const data = responseData.results || responseData;

        if (!Array.isArray(data) || data.length === 0) {
            container.innerHTML = '<p class="text-sm text-gray-500 bg-white p-6 rounded-2xl border border-gray-100 text-center col-span-full">No cover letters found. Generate one for a job to see it here.</p>';
            return;
        }

        const cards = data.map(match => {
            const opp = match.opportunity;
            const date = formatDate(match.created_at, true);
            return `
                <div class="bg-white p-6 rounded-2xl border border-emerald-100 shadow-sm hover:shadow-md transition-all">
                    <div class="flex justify-between items-start mb-4">
                        <span class="text-xs font-bold text-emerald-600 bg-emerald-50 px-3 py-1 rounded-full"><i class="fa-solid fa-file-contract mr-1"></i> Cover Letter</span>
                        <span class="text-xs font-medium text-slate-400">${date}</span>
                    </div>
                    <h4 class="text-lg font-bold text-slate-900 mb-1">${escapeHtml(opp.title)}</h4>
                    <p class="text-xs font-semibold text-indigo-500 uppercase tracking-wide mb-4">${escapeHtml(opp.provider)}</p>
                    <div class="bg-slate-50 p-4 rounded-xl text-sm text-slate-600 mb-4 line-clamp-3 h-24 overflow-hidden relative">
                        <div class="absolute bottom-0 left-0 right-0 h-10 bg-gradient-to-t from-slate-50 to-transparent"></div>
                        ${escapeHtml(match.cover_letter)}
                    </div>
                    <button type="button" onclick="generateCoverLetter(${opp.id})" class="w-full bg-emerald-50 hover:bg-emerald-100 text-emerald-700 text-sm font-bold py-3 rounded-xl transition-colors">
                        Read Full Letter &rarr;
                    </button>
                </div>
            `;
        });
        container.innerHTML = cards.join('');
    } catch (e) {
        console.error('fetchCoverLetterHistory error:', e);
        container.innerHTML = '<p class="text-sm text-red-500 bg-white p-6 rounded-2xl border border-red-100 text-center col-span-full">Servers are currently offline or unavailable. Error loading cover letters.</p>';
    }
}
