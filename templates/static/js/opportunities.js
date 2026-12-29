let opportunitiesAbortController = null;
let recommendationsAbortController = null;
let savedOpportunitiesAbortController = null;

function buildActionLink(url, label, gradientClasses) {
    const safeUrl = safeExternalUrl(url);
    if (safeUrl === '#') {
        return `<button type="button" disabled class="flex-1 ml-3 text-center bg-slate-200 text-slate-400 text-sm font-bold px-4 py-3 rounded-xl cursor-not-allowed">${label} &rarr;</button>`;
    }
    return `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer" class="flex-1 ml-3 text-center ${gradientClasses} text-white text-sm font-bold px-4 py-3 rounded-xl transition-all duration-300 shadow-md hover:shadow-lg">${label} &rarr;</a>`;
}

function buildCoverLetterButton(oppId, hasCoverLetter) {
    if (hasCoverLetter) {
        return `<button type="button" data-opp-id="${oppId}" onclick="generateCoverLetter(${oppId})" class="ml-3 flex-1 bg-emerald-50 border border-emerald-200 hover:bg-emerald-100 text-emerald-700 text-sm font-bold px-3 py-3 rounded-xl transition-colors shadow-sm"><i class="fa-solid fa-file-lines mr-2"></i> View Cover Letter</button>`;
    }
    return `<button type="button" data-opp-id="${oppId}" onclick="generateCoverLetter(${oppId})" class="ml-3 flex-1 bg-white border border-indigo-100 hover:bg-indigo-50 text-indigo-600 text-sm font-bold px-3 py-3 rounded-xl transition-colors shadow-sm"><i class="fa-solid fa-pen-nib mr-2"></i> Cover Letter</button>`;
}

function searchOpportunity(query) {
    query = decodeURIComponent(query);
    fetchRecommendedCourses([], query);
    switchTab('opportunities');
    document.getElementById('searchOpp').value = query;
    const typeSelect = document.getElementById('typeOpp');
    const matchingOption = Array.from(typeSelect.options).find(
        opt => opt.value.toLowerCase() === 'course'
    );
    if (matchingOption) {
        typeSelect.value = matchingOption.value;
    }
    fetchOpportunities();
}

async function fetchDynamicTypes() {
    try {
        const res = await fetch(`${API_BASE_URL}/opportunities/types/`);
        if (res.ok) {
            const types = await res.json();
            const typeSelect = document.getElementById('typeOpp');
            const savedTypeSelect = document.getElementById('savedTypeFilter');
            types.forEach(t => {
                const opt = document.createElement('option');
                opt.value = t;
                opt.textContent = t;
                typeSelect.appendChild(opt);

                if (savedTypeSelect) {
                    const optSaved = document.createElement('option');
                    optSaved.value = t;
                    optSaved.textContent = t;
                    savedTypeSelect.appendChild(optSaved);
                }
            });
        }
    } catch (e) {
        console.warn('Unable to load opportunity types:', e);
    }
}

async function fetchDynamicProviders() {
    try {
        const res = await fetch(`${API_BASE_URL}/opportunities/providers/`);
        if (res.ok) {
            const providers = await res.json();
            const providerSelect = document.getElementById('providerOpp');
            const savedProviderSelect = document.getElementById('savedProviderFilter');
            providers.forEach(p => {
                const opt = document.createElement('option');
                opt.value = p;
                opt.textContent = p;
                providerSelect.appendChild(opt);

                if (savedProviderSelect) {
                    const optSaved = document.createElement('option');
                    optSaved.value = p;
                    optSaved.textContent = p;
                    savedProviderSelect.appendChild(optSaved);
                }
            });
        }
    } catch (e) {
        console.warn('Unable to load opportunity providers:', e);
    }
}

async function fetchOpportunities(page = 1) {
    if (opportunitiesAbortController) {
        opportunitiesAbortController.abort();
    }
    const controller = new AbortController();
    opportunitiesAbortController = controller;

    const search = document.getElementById('searchOpp').value;
    const type = document.getElementById('typeOpp').value;
    const provider = document.getElementById('providerOpp').value;
    const sort = document.getElementById('sortOpp').value;

    let url = `${API_BASE_URL}/opportunities/?page=${encodeURIComponent(page)}&ordering=${encodeURIComponent(sort)}`;
    if (search) url += `&search=${encodeURIComponent(search)}`;
    if (type) url += `&type=${encodeURIComponent(type)}`;
    if (provider) url += `&provider=${encodeURIComponent(provider)}`;

    const container = document.getElementById('schemesContainer');
    const pag = document.getElementById('paginationControls');

    try {
        const res = await fetch(url, { credentials: 'include', signal: controller.signal });
        if (!res.ok) {
            throw new Error(`HTTP ${res.status}`);
        }
        const data = await res.json();
        if (controller.signal.aborted) return;

        const results = data.results || data;
        if (!Array.isArray(results) || results.length === 0) {
            pag.innerHTML = '';
            container.innerHTML = '<p class="text-sm text-gray-500 col-span-2 text-center py-8">No opportunities found for this query.</p>';
            return;
        }

        const cards = results.map(opp => {
            const isVideo = (opp.provider || '').toLowerCase().includes('youtube')
                || (opp.url || '').toLowerCase().includes('youtube');
            const coverLetterBtn = ['job', 'internship'].includes((opp.opportunity_type || '').toLowerCase())
                ? buildCoverLetterButton(opp.id, Boolean(opp.has_cover_letter))
                : '';
            const actionBtn = buildActionLink(
                opp.url,
                isVideo ? 'View Now' : 'Apply Now',
                'bg-gradient-to-r from-slate-800 to-slate-900 hover:from-indigo-600 hover:to-indigo-700'
            );

            return `
                <div class="bg-white p-6 md:p-8 rounded-3xl border border-gray-100 shadow-lg hover:shadow-xl flex flex-col justify-between transition-all duration-300 hover:-translate-y-1">
                    <div>
                        <div class="flex justify-between items-start mb-4">
                            <span class="px-3 py-1 text-[10px] font-black uppercase tracking-wider rounded-full ${opp.is_free ? 'bg-emerald-100/50 text-emerald-700' : 'bg-amber-100/50 text-amber-700'}">${escapeHtml(opp.stipend_or_cost || 'Not specified')}</span>
                            <span class="text-[10px] font-bold text-slate-400 uppercase tracking-widest">${escapeHtml(opp.opportunity_type || 'Opportunity')}</span>
                        </div>
                        <h4 class="text-xl font-extrabold text-slate-900 mb-2 leading-tight">${escapeHtml(opp.title || 'Untitled opportunity')}</h4>
                        <p class="text-xs text-indigo-500 font-bold mb-4 uppercase tracking-wide">${escapeHtml(opp.provider || 'Unknown provider')} &bull; ${escapeHtml(opp.mode || 'Not specified')} &bull; ${escapeHtml(opp.location || 'Not specified')}</p>
                        <p class="text-sm text-slate-500 font-medium mb-6 leading-relaxed">${escapeHtml((opp.description || '').substring(0, 120))}${opp.description && opp.description.length > 120 ? '...' : ''}</p>
                    </div>
                    <div class="pt-5 border-t border-slate-50 flex justify-between items-center relative z-10">
                        <button type="button" aria-label="Toggle bookmark" onclick="toggleBookmark(${opp.id}, this)" class="w-12 h-12 rounded-xl flex items-center justify-center transition-all duration-300 shadow-sm text-slate-400 bg-white border border-slate-200 hover:text-rose-500 hover:border-rose-200 hover:bg-rose-50">
                            <i class="fa-regular fa-heart text-xl"></i>
                        </button>
                        ${coverLetterBtn}
                        ${actionBtn}
                    </div>
                </div>
            `;
        });
        container.innerHTML = cards.join('');

        const paginationButtons = [];
        if (data.previous) {
            paginationButtons.push(`<button type="button" onclick="fetchOpportunities(${page - 1})" class="px-4 py-2 bg-white border border-gray-200 rounded-lg shadow-sm hover:bg-gray-50 font-medium text-sm transition-colors">Previous</button>`);
        }
        if (data.next) {
            paginationButtons.push(`<button type="button" onclick="fetchOpportunities(${page + 1})" class="px-4 py-2 bg-white border border-gray-200 rounded-lg shadow-sm hover:bg-gray-50 font-medium text-sm transition-colors ml-2">Next</button>`);
        }
        pag.innerHTML = paginationButtons.join('');
    } catch (e) {
        if (e.name === 'AbortError') {
            console.debug('fetchOpportunities aborted');
            return;
        }
        console.error('fetchOpportunities error:', e);
        container.innerHTML = '<p class="text-sm text-rose-500 bg-rose-50 p-6 rounded-2xl border border-rose-100 text-center col-span-full">Servers are currently offline or unavailable. Please try again later.</p>';
        pag.innerHTML = '';
    }
}

async function fetchRecommendations() {
    const container = document.getElementById('recommendationsContainer');
    if (!container) return;

    if (recommendationsAbortController) {
        recommendationsAbortController.abort();
    }
    const controller = new AbortController();
    recommendationsAbortController = controller;

    try {
        const res = await fetch(`${API_BASE_URL}/recommendations/`, {
            credentials: 'include',
            signal: controller.signal
        });
        if (!res.ok) {
            container.innerHTML = '';
            container.classList.add('hidden');
            return;
        }
        const data = await res.json();
        if (controller.signal.aborted) return;

        const allMatches = [...(data.schemes || []), ...(data.opportunities || [])];
        if (allMatches.length === 0) {
            container.innerHTML = '';
            container.classList.add('hidden');
            return;
        }

        const cards = [
            '<div class="col-span-full mb-2 flex items-center space-x-2"><i class="fa-solid fa-sparkles text-amber-500"></i><h4 class="text-sm font-bold text-indigo-700 uppercase tracking-wider">AI-Curated For Your Profile</h4></div>'
        ];

        allMatches.slice(0, 6).forEach(match => {
            const opp = match.opportunity;
            const score = match.relevance_score;
            const scoreClasses = score >= 70
                ? 'bg-emerald-100/80 text-emerald-700'
                : score >= 40
                    ? 'bg-amber-100/80 text-amber-700'
                    : 'bg-gray-100/80 text-gray-700';
            const coverLetterBtn = ['job', 'internship'].includes((opp.opportunity_type || '').toLowerCase())
                ? buildCoverLetterButton(opp.id, Boolean(match.cover_letter))
                : '';
            const actionBtn = buildActionLink(
                opp.url,
                'View',
                'bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500'
            );

            cards.push(`
                <div class="bg-white p-6 md:p-8 rounded-3xl border border-indigo-50 shadow-md flex flex-col justify-between hover:shadow-xl hover:border-indigo-100 transition-all duration-300 relative overflow-hidden hover:-translate-y-1">
                    <div class="absolute -right-4 -top-4 w-32 h-32 bg-gradient-to-br from-indigo-400 to-purple-400 rounded-full opacity-10 blur-2xl pointer-events-none"></div>
                    <div class="relative z-10">
                        <div class="flex justify-between items-start mb-4">
                            <span class="px-3 py-1 text-[10px] font-black rounded-full ${scoreClasses} shadow-sm uppercase tracking-widest"><i class="fa-solid fa-bolt mr-1"></i> Match: ${score}%</span>
                            <span class="text-[10px] font-bold text-slate-400 uppercase tracking-widest">${escapeHtml(opp.opportunity_type || 'Opportunity')}</span>
                        </div>
                        <h4 class="text-xl font-extrabold text-slate-900 mb-2 leading-tight">${escapeHtml(opp.title || 'Untitled opportunity')}</h4>
                        <p class="text-xs text-indigo-500 font-bold mb-4 uppercase tracking-wide">${escapeHtml(opp.provider || 'Unknown provider')} &bull; ${escapeHtml(opp.mode || 'Not specified')}</p>
                        <p class="text-sm text-slate-500 font-medium mb-4 leading-relaxed">${escapeHtml((opp.description || '').substring(0, 100))}${opp.description && opp.description.length > 100 ? '...' : ''}</p>
                        <div class="bg-indigo-50/50 p-4 rounded-2xl border border-indigo-50 mb-6">
                            <p class="text-xs text-indigo-700 italic font-semibold leading-relaxed">💡 ${escapeHtml(match.reasoning || 'No match explanation available.')}</p>
                        </div>
                    </div>
                    <div class="pt-5 border-t border-indigo-50 flex justify-between items-center relative z-10">
                        <button type="button" aria-label="Toggle bookmark" onclick="toggleBookmark(${opp.id}, this)" class="w-12 h-12 rounded-xl flex items-center justify-center transition-all duration-300 shadow-sm ${match.is_bookmarked ? 'text-rose-500 bg-rose-50 hover:bg-rose-100 border border-rose-100' : 'text-slate-400 bg-white border border-slate-200 hover:text-rose-500 hover:border-rose-200 hover:bg-rose-50'}">
                            <i class="${match.is_bookmarked ? 'fa-solid' : 'fa-regular'} fa-heart text-xl"></i>
                        </button>
                        ${coverLetterBtn}
                        ${actionBtn}
                    </div>
                </div>
            `);
        });

        container.innerHTML = cards.join('');
        container.classList.remove('hidden');
        showToast(`Found ${allMatches.length} AI-matched opportunities tailored for you!`, 'success');
    } catch (e) {
        if (e.name === 'AbortError') {
            console.debug('fetchRecommendations aborted');
            return;
        }
        console.error('fetchRecommendations error:', e);
        container.innerHTML = '<p class="text-sm text-rose-500 bg-rose-50 p-6 rounded-2xl border border-rose-100 text-center col-span-full">Servers are currently offline. Unable to load AI recommendations.</p>';
        container.classList.remove('hidden');
    }
}

async function fetchSavedOpportunities() {
    const container = document.getElementById('savedContainer');
    if (!container) return;

    if (savedOpportunitiesAbortController) {
        savedOpportunitiesAbortController.abort();
    }
    const controller = new AbortController();
    savedOpportunitiesAbortController = controller;

    try {
        const res = await fetch(`${API_BASE_URL}/recommendations/`, {
            credentials: 'include',
            signal: controller.signal
        });
        if (!res.ok) return;
        const data = await res.json();
        if (controller.signal.aborted) return;

        let allMatches = [...(data.schemes || []), ...(data.opportunities || [])].filter(m => m.is_bookmarked);

        const filterValue = document.getElementById('savedTypeFilter')?.value;
        if (filterValue) {
            allMatches = allMatches.filter(m => m.opportunity.opportunity_type === filterValue);
        }

        const providerFilterValue = document.getElementById('savedProviderFilter')?.value;
        if (providerFilterValue) {
            allMatches = allMatches.filter(m => (m.opportunity.provider || '').toLowerCase().startsWith(providerFilterValue.toLowerCase()));
        }

        if (allMatches.length === 0) {
            container.innerHTML = '<p class="text-sm text-gray-500 col-span-2 text-center py-8">No saved matches yet. Bookmark opportunities from the Dashboard to see them here.</p>';
            return;
        }

        const cards = allMatches.map(match => {
            const opp = match.opportunity;
            const isViewOnly = (opp.provider || '').toLowerCase().includes('youtube')
                || (opp.url || '').toLowerCase().includes('youtube')
                || (opp.opportunity_type || '').toLowerCase().includes('course');
            const coverLetterBtn = ['job', 'internship'].includes((opp.opportunity_type || '').toLowerCase())
                ? buildCoverLetterButton(opp.id, Boolean(match.cover_letter))
                : '';
            const actionBtn = buildActionLink(
                opp.url,
                isViewOnly ? 'View Now' : 'Apply Now',
                'bg-gradient-to-r from-slate-800 to-slate-900 hover:from-indigo-600 hover:to-indigo-700'
            );

            return `
                <div class="bg-white p-6 md:p-8 rounded-3xl border border-rose-50 shadow-md hover:shadow-xl flex flex-col justify-between transition-all duration-300 hover:-translate-y-1 relative overflow-hidden">
                    <div class="absolute -right-8 -top-8 w-32 h-32 bg-rose-400 rounded-full opacity-5 blur-2xl pointer-events-none"></div>
                    <div class="relative z-10">
                        <div class="flex justify-between items-start mb-4">
                            <span class="px-3 py-1 text-[10px] font-black uppercase tracking-wider rounded-full bg-emerald-100/50 text-emerald-700">${escapeHtml(opp.stipend_or_cost || 'Not specified')}</span>
                            <span class="text-[10px] font-bold text-slate-400 uppercase tracking-widest">${escapeHtml(opp.opportunity_type || 'Opportunity')}</span>
                        </div>
                        <h4 class="text-xl font-extrabold text-slate-900 mb-2 leading-tight">${escapeHtml(opp.title || 'Untitled opportunity')}</h4>
                        <p class="text-xs text-indigo-500 font-bold mb-4 uppercase tracking-wide">${escapeHtml(opp.provider || 'Unknown provider')}</p>
                        <p class="text-sm text-slate-500 font-medium mb-6 leading-relaxed">${escapeHtml((opp.description || '').substring(0, 120))}${opp.description && opp.description.length > 120 ? '...' : ''}</p>
                    </div>
                    <div class="pt-5 border-t border-slate-50 flex justify-between items-center relative z-10">
                        <button type="button" onclick="toggleBookmark(${opp.id}, this)" class="text-rose-500 hover:text-slate-400 text-sm font-bold px-3 py-3 transition-colors bg-rose-50 rounded-xl hover:bg-slate-50"><i class="fa-solid fa-heart mr-2"></i> Unsave</button>
                        ${coverLetterBtn}
                        ${actionBtn}
                    </div>
                </div>
            `;
        });
        container.innerHTML = cards.join('');
    } catch (e) {
        if (e.name === 'AbortError') {
            console.debug('fetchSavedOpportunities aborted');
            return;
        }
        console.error('fetchSavedOpportunities error:', e);
        container.innerHTML = '<p class="text-sm text-rose-500 bg-rose-50 p-6 rounded-2xl border border-rose-100 text-center col-span-full">Servers are currently offline or unavailable. Please try again later.</p>';
    }
}

async function toggleBookmark(oppId, btnElement) {
    if (!currentUserId) {
        showToast('Please login to save opportunities', 'error');
        return;
    }

    const icon = btnElement.querySelector('i');
    const isCurrentlySaved = icon.classList.contains('fa-solid');

    if (isCurrentlySaved) {
        icon.classList.remove('fa-solid');
        icon.classList.add('fa-regular');
        btnElement.classList.replace('text-rose-500', 'text-gray-400');
        btnElement.classList.replace('bg-rose-50', 'bg-gray-50');
        btnElement.classList.replace('hover:bg-rose-100', 'hover:bg-rose-50');
    } else {
        icon.classList.remove('fa-regular');
        icon.classList.add('fa-solid');
        btnElement.classList.replace('text-gray-400', 'text-rose-500');
        btnElement.classList.replace('bg-gray-50', 'bg-rose-50');
        btnElement.classList.replace('hover:bg-rose-50', 'hover:bg-rose-100');
    }

    try {
        const res = await csrfFetch(`${API_BASE_URL}/bookmark/${oppId}/`, {
            method: 'POST'
        });
        if (!res.ok) throw new Error('Failed to toggle bookmark');

        if (isCurrentlySaved) {
            showToast('Opportunity removed from saved matches.', 'info');
        } else {
            showToast('Opportunity saved successfully!', 'success');
        }

        if (document.getElementById('section-saved').classList.contains('hidden') === false) {
            fetchSavedOpportunities();
        }
    } catch (e) {
        console.error(e);
        showToast('Failed to sync bookmark. Please try again.', 'error');
        icon.classList.toggle('fa-solid', isCurrentlySaved);
        icon.classList.toggle('fa-regular', !isCurrentlySaved);
        btnElement.classList.toggle('text-rose-500', isCurrentlySaved);
        btnElement.classList.toggle('text-gray-400', !isCurrentlySaved);
        btnElement.classList.toggle('bg-rose-50', isCurrentlySaved);
        btnElement.classList.toggle('bg-gray-50', !isCurrentlySaved);
    }
}

async function generateCoverLetter(oppId) {
    if (!currentUserId) {
        showToast('Please login to generate cover letters', 'error');
        return;
    }

    const modal = document.getElementById('coverLetterModal');
    const content = document.getElementById('coverLetterContent');
    modal.classList.remove('hidden');
    content.innerHTML = '<div class="flex flex-col items-center justify-center h-full text-indigo-500"><i class="fa-solid fa-spinner fa-spin text-3xl mb-3"></i><p>CareerAI is writing your personalized cover letter...</p></div>';

    try {
        const res = await csrfFetch(`${API_BASE_URL}/cover-letter/${oppId}/`, {
            method: 'POST'
        });
        const data = await res.json();

        if (res.ok) {
            content.innerText = data.cover_letter;
            const buttons = document.querySelectorAll(`button[data-opp-id="${oppId}"]`);
            buttons.forEach(btn => {
                btn.className = 'ml-3 flex-1 bg-emerald-50 border border-emerald-200 hover:bg-emerald-100 text-emerald-700 text-sm font-bold px-3 py-3 rounded-xl transition-colors shadow-sm';
                btn.innerHTML = '<i class="fa-solid fa-file-lines mr-2"></i> View Cover Letter';
            });
        } else {
            content.innerHTML = `<div class="text-rose-500 text-center"><i class="fa-solid fa-triangle-exclamation mb-2 text-2xl"></i><p>${escapeHtml(data.error || 'Failed to generate cover letter.')}</p></div>`;
        }
    } catch (e) {
        console.error(e);
        content.innerHTML = '<div class="text-rose-500 text-center"><i class="fa-solid fa-wifi mb-2 text-2xl"></i><p>Network error connecting to AI service.</p></div>';
    }
}

function closeCoverLetterModal() {
    document.getElementById('coverLetterModal').classList.add('hidden');
}

function copyCoverLetter() {
    const text = document.getElementById('coverLetterContent').innerText;
    if (text) {
        navigator.clipboard.writeText(text)
            .then(() => {
                showToast('Cover letter copied to clipboard!', 'success');
            })
            .catch((err) => {
                console.error(err);
                showToast('Unable to copy to clipboard.', 'error');
            });
    }
}
