function switchTab(tabKey) {
    document.querySelectorAll('.content-view').forEach(el => el.classList.add('hidden'));
    document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active-tab'));

    document.getElementById(`section-${tabKey}`).classList.remove('hidden');
    document.getElementById(`tab-${tabKey}`).classList.add('active-tab');

    if (tabKey === 'opportunities') fetchOpportunities();
    if (tabKey === 'saved') fetchSavedOpportunities();
    if (tabKey === 'history') fetchResumeHistory();
}

window.onload = async () => {
    await syncAuthSession();
    fetchDynamicTypes();
    fetchDynamicProviders();
    fetchCareerPaths();
};
