const configuredApiBaseUrl = window.CAREERAI_CONFIG?.apiBaseUrl
    || document.querySelector('meta[name="careerai-api-base-url"]')?.content;
const API_BASE_URL = (configuredApiBaseUrl || (
    ['localhost', '127.0.0.1'].includes(window.location.hostname)
        ? `${window.location.protocol}//${window.location.hostname}:8000/api`
        : '/api'
)).replace(/\/$/, '');
const BACKEND_ORIGIN = API_BASE_URL.replace(/\/api$/, '');
const GOOGLE_CLIENT_ID = window.CAREERAI_CONFIG?.googleClientId
    || document.querySelector('meta[name="careerai-google-client-id"]')?.content
    || '';

let currentUserId = localStorage.getItem('user_id');
let currentProfileId = null;
let cachedCsrfToken = null;

async function ensureCsrfToken(forceRefresh = false) {
    if (cachedCsrfToken && !forceRefresh) return cachedCsrfToken;
    const res = await fetch(`${API_BASE_URL}/auth/csrf/`, {
        credentials: 'include'
    });
    if (!res.ok) {
        throw new Error('Failed to fetch CSRF token');
    }
    const data = await res.json();
    cachedCsrfToken = data.csrfToken || '';
    return cachedCsrfToken;
}

async function csrfFetch(url, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const isStateChanging = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method);

    const executeRequest = async (forceRefresh) => {
        const headers = new Headers(options.headers || {});
        if (isStateChanging) {
            const token = await ensureCsrfToken(forceRefresh);
            if (token) headers.set('X-CSRFToken', token);
        }
        return fetch(url, {
            ...options,
            headers,
            credentials: 'include'
        });
    };

    const response = await executeRequest(false);
    if (isStateChanging && response.status === 403) {
        try {
            return await executeRequest(true);
        } catch (refreshError) {
            console.warn('CSRF token refresh failed after 403:', refreshError);
            return response;
        }
    }
    return response;
}

function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#039;'
    }[character]));
}

function safeExternalUrl(value) {
    try {
        const url = new URL(value, window.location.origin);
        if (!['http:', 'https:'].includes(url.protocol)) return '#';
        return escapeHtml(url.href);
    } catch (error) {
        return '#';
    }
}

function encodeInlineValue(value) {
    return encodeURIComponent(String(value ?? ''));
}

function resolveMediaUrl(value) {
    if (!value) return '#';
    if (String(value).startsWith('/')) {
        return safeExternalUrl(`${BACKEND_ORIGIN}${value}`);
    }
    return safeExternalUrl(value);
}

function formatDate(value, includeTime = false) {
    if (!value) return 'Date unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return 'Date unavailable';
    return date.toLocaleString(undefined, includeTime
        ? { dateStyle: 'medium', timeStyle: 'short' }
        : { dateStyle: 'medium' });
}

function showToast(message, type = 'success') {
    const container = document.getElementById('toastContainer');
    if (!container) return;

    const toast = document.createElement('div');
    toast.className = 'toast-enter min-w-[300px] px-6 py-3 rounded-lg shadow-xl flex items-center justify-between pointer-events-auto border-l-4';

    const content = document.createElement('div');
    content.className = 'flex items-center';

    const icon = document.createElement('i');
    const textSpan = document.createElement('span');
    textSpan.className = 'font-medium';
    textSpan.textContent = String(message ?? '');

    if (type === 'success') {
        toast.classList.add('bg-white', 'border-emerald-500', 'text-gray-800');
        icon.className = 'fa-solid fa-circle-check text-emerald-500 mr-3 text-lg';
    } else if (type === 'error') {
        toast.classList.add('bg-white', 'border-red-500', 'text-gray-800');
        icon.className = 'fa-solid fa-circle-exclamation text-red-500 mr-3 text-lg';
    } else {
        toast.classList.add('bg-gray-800', 'border-gray-600', 'text-white');
        icon.className = 'fa-solid fa-bell text-gray-300 mr-3 text-lg';
    }

    content.appendChild(icon);
    content.appendChild(textSpan);
    toast.appendChild(content);
    container.appendChild(toast);

    requestAnimationFrame(() => {
        toast.classList.remove('toast-enter');
        toast.classList.add('toast-enter-active');
    });

    setTimeout(() => {
        toast.classList.remove('toast-enter-active');
        toast.classList.add('toast-exit-active');
        setTimeout(() => toast.remove(), 900);
    }, 9000);
}
