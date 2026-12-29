function setLoggedInControls(username) {
    const displayName = username || 'Student';
    document.getElementById('loginBtn').classList.add('hidden');
    const profileControls = document.getElementById('userProfileControls');
    profileControls.classList.remove('hidden');
    profileControls.classList.add('flex');
    document.getElementById('loggedInUser').innerText = displayName;
    document.getElementById('tab-saved').classList.remove('hidden');
    document.getElementById('tab-history').classList.remove('hidden');
}

function clearLoggedOutControls() {
    cachedCsrfToken = null;
    currentUserId = null;
    currentProfileId = null;
    localStorage.removeItem('user_id');
    localStorage.removeItem('username');
    localStorage.removeItem('saved_resume_pdf');
    document.getElementById('loginBtn').classList.remove('hidden');
    document.getElementById('tab-saved').classList.add('hidden');
    document.getElementById('tab-history').classList.add('hidden');
    const profileControls = document.getElementById('userProfileControls');
    profileControls.classList.add('hidden');
    profileControls.classList.remove('flex');
    document.getElementById('loggedInUser').innerText = '';
    const recommendationsContainer = document.getElementById('recommendationsContainer');
    if (recommendationsContainer) {
        recommendationsContainer.innerHTML = '';
        recommendationsContainer.classList.add('hidden');
    }
}

async function syncAuthSession() {
    try {
        const res = await fetch(`${API_BASE_URL}/auth/me/`, {
            credentials: 'include'
        });
        if (!res.ok) {
            clearLoggedOutControls();
            return;
        }
        const data = await res.json();
        if (data.authenticated && data.user_id) {
            const username = data.username || data.email || 'Student';
            currentUserId = data.user_id;
            localStorage.setItem('user_id', data.user_id);
            localStorage.setItem('username', username);
            setLoggedInControls(username);
            if (data.profile) {
                currentProfileId = data.profile.id || null;
                document.getElementById('page-title').innerText = `Welcome, ${data.profile.full_name || username}`;
                fetchRecommendations();
            } else {
                fetchProfile();
            }
            return;
        }
        clearLoggedOutControls();
    } catch (e) {
        console.warn('Session sync failed:', e);
        clearLoggedOutControls();
    }
}

async function fetchProfile() {
    try {
        const res = await fetch(`${API_BASE_URL}/profiles/`, {
            credentials: 'include'
        });
        if (res.ok) {
            const data = await res.json();
            const profiles = data.results || data;
            if (profiles.length > 0) {
                currentProfileId = profiles[0].id || currentProfileId;
                document.getElementById('page-title').innerText = `Welcome, ${profiles[0].full_name || localStorage.getItem('username') || 'Student'}`;
                fetchRecommendations();
            }
        } else if (res.status === 401 || res.status === 403) {
            console.warn('Session expired or unauthorized. Logging out locally.');
            clearLoggedOutControls();
            switchTab('dashboard');
            showToast('Session expired. Please log in again.', 'info');
        }
    } catch (e) {
        console.error('Error fetching profile', e);
    }
}

function showLogin() {
    document.getElementById('loginModal').classList.remove('hidden');
}

function closeLogin() {
    document.getElementById('loginModal').classList.add('hidden');
}

function toggleAuth(mode) {
    const loginForm = document.getElementById('loginFormContainer');
    const registerForm = document.getElementById('registerFormContainer');
    const tabLogin = document.getElementById('tabLogin');
    const tabRegister = document.getElementById('tabRegister');

    if (mode === 'login') {
        loginForm.classList.remove('hidden');
        registerForm.classList.add('hidden');
        tabLogin.classList.add('border-indigo-600', 'text-indigo-600');
        tabLogin.classList.remove('border-transparent', 'text-gray-500');
        tabRegister.classList.remove('border-indigo-600', 'text-indigo-600');
        tabRegister.classList.add('border-transparent', 'text-gray-500');
    } else {
        loginForm.classList.add('hidden');
        registerForm.classList.remove('hidden');
        tabRegister.classList.add('border-indigo-600', 'text-indigo-600');
        tabRegister.classList.remove('border-transparent', 'text-gray-500');
        tabLogin.classList.remove('border-indigo-600', 'text-indigo-600');
        tabLogin.classList.add('border-transparent', 'text-gray-500');
    }
}

async function socialLogin() {
    if (!GOOGLE_CLIENT_ID) {
        showToast('Google Login is not configured. Please use standard login for now.', 'info');
        return;
    }

    if (!window.google?.accounts?.id) {
        showToast('Google Login is still loading. Please try again.', 'error');
        return;
    }

    window.google.accounts.id.initialize({
        client_id: GOOGLE_CLIENT_ID,
        callback: handleGoogleCredential,
        cancel_on_tap_outside: true
    });
    window.google.accounts.id.prompt((notification) => {
        if (notification.isNotDisplayed() || notification.isSkippedMoment()) {
            showToast('Google Login could not open. Please try again or use standard login.', 'error');
        }
    });
}

async function handleGoogleCredential(response) {
    if (!response?.credential) {
        showToast('Google did not return a valid credential.', 'error');
        return;
    }

    try {
        const res = await csrfFetch(`${API_BASE_URL}/social-login/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: response.credential })
        });
        const data = await res.json();
        if (!res.ok) {
            throw new Error(data.error || 'Google Login failed');
        }
        const username = data.username || data.email || 'Student';
        cachedCsrfToken = null;
        currentUserId = data.user_id;
        localStorage.setItem('user_id', data.user_id);
        localStorage.setItem('username', username);
        setLoggedInControls(username);
        closeLogin();
        showToast('Successfully logged in with Google!', 'success');
        fetchProfile();
    } catch (error) {
        console.error('Google Login error:', error);
        showToast(error.message || 'Error connecting to server', 'error');
    }
}

async function standardLogin() {
    const username = document.getElementById('loginUsername').value;
    const password = document.getElementById('loginPassword').value;

    if (!username || !password) {
        showToast('Please enter username and password', 'error');
        return;
    }

    try {
        const res = await csrfFetch(`${API_BASE_URL}/login/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password })
        });
        const data = await res.json();
        if (res.ok) {
            const displayUsername = data.username || username;
            cachedCsrfToken = null;
            currentUserId = data.user_id;
            localStorage.setItem('user_id', data.user_id);
            localStorage.setItem('username', displayUsername);
            setLoggedInControls(displayUsername);
            closeLogin();
            showToast('Successfully logged in!', 'success');
            fetchProfile();
        } else {
            showToast(data.error || 'Login failed', 'error');
        }
    } catch (e) {
        console.error(e);
        showToast('Error connecting to server', 'error');
    }
}

async function standardRegister() {
    const username = document.getElementById('registerUsername').value;
    const email = document.getElementById('registerEmail').value;
    const password = document.getElementById('registerPassword').value;

    if (!username || !password) {
        showToast('Please enter username and password', 'error');
        return;
    }

    try {
        const res = await csrfFetch(`${API_BASE_URL}/register/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, email, password })
        });
        const data = await res.json();
        if (res.ok) {
            const displayUsername = data.username || username;
            cachedCsrfToken = null;
            currentUserId = data.user_id;
            localStorage.setItem('user_id', data.user_id);
            localStorage.setItem('username', displayUsername);
            setLoggedInControls(displayUsername);
            closeLogin();
            showToast('Account created successfully!', 'success');
            fetchProfile();
        } else {
            showToast(data.error || 'Registration failed', 'error');
        }
    } catch (e) {
        console.error(e);
        showToast('Error connecting to server', 'error');
    }
}

async function logout() {
    try {
        const res = await csrfFetch(`${API_BASE_URL}/logout/`, {
            method: 'POST'
        });
        if (res.ok) {
            clearLoggedOutControls();
            showToast('Successfully logged out!', 'success');

            document.getElementById('page-title').innerText = 'Welcome, Student';
            document.getElementById('targetRole').innerText = 'N/A';
            document.getElementById('targetSub').innerText = 'Upload your resume to let our AI extract validated skills and match you with industry benchmarks.';
            document.getElementById('readinessScore').innerText = '--';
            document.getElementById('skillsTableBody').innerHTML = '<tr><td colspan="3" class="py-4 px-6 text-center text-gray-500">Upload resume to view analysis</td></tr>';
            document.getElementById('schemesContainer').innerHTML = '';
            document.getElementById('resumeTipsContainer').innerHTML = '<li class="p-4 bg-gray-50 rounded-lg text-sm text-gray-700 border-l-4 border-indigo-500">Upload a resume to generate specific formatting and quantitative metric improvements.</li>';
            document.getElementById('interviewQuestionsContainer').innerHTML = '<p class="text-sm text-gray-400">Upload your resume to formulate custom technical questions.</p>';
            const structuredSummary = document.getElementById('structuredResumeSummary');
            if (structuredSummary) {
                structuredSummary.innerHTML = '<p class="text-slate-400">Upload a resume to view structured projects, experience, and education.</p>';
            }
            const savedContainer = document.getElementById('savedContainer');
            if (savedContainer) {
                savedContainer.innerHTML = '<p class="text-sm text-gray-500">No saved matches yet. Bookmark opportunities to see them here.</p>';
            }
            const historyContainer = document.getElementById('historyContainer');
            if (historyContainer) {
                historyContainer.className = 'space-y-4';
                historyContainer.innerHTML = '<p class="text-sm text-gray-500 bg-white p-6 rounded-2xl border border-gray-100 text-center">No history found. Upload a resume to see your analysis timeline here.</p>';
            }
            const coverLetterHistoryContainer = document.getElementById('coverLetterHistoryContainer');
            if (coverLetterHistoryContainer) {
                coverLetterHistoryContainer.innerHTML = '<p class="text-sm text-gray-500 bg-white p-6 rounded-2xl border border-gray-100 text-center col-span-full">No cover letters found. Generate one for a job to see it here.</p>';
            }
        }
    } catch (e) {
        console.error(e);
        showToast('Error during logout', 'error');
    }
}

function togglePasswordVisibility(inputId, iconId) {
    const input = document.getElementById(inputId);
    const icon = document.getElementById(iconId);

    if (input.type === 'password') {
        input.type = 'text';
        icon.classList.remove('fa-eye');
        icon.classList.add('fa-eye-slash');
    } else {
        input.type = 'password';
        icon.classList.remove('fa-eye-slash');
        icon.classList.add('fa-eye');
    }
}
