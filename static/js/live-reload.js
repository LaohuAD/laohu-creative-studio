(function () {
    if (!['localhost', '127.0.0.1', '[::1]', '::1'].includes(location.hostname)) return;
    const notice = document.getElementById('interfaceUpdateNotice');
    // Embedded settings canvases share their host's update notice.
    if (!notice || window.frameElement?.ownerDocument.getElementById('interfaceUpdateNotice')) return;

    let baseline = '';
    let checking = false;
    async function check() {
        if (checking || document.hidden || !notice.hidden) return;
        checking = true;
        try {
            const response = await fetch('/api/static-revision', { cache: 'no-store' });
            if (!response.ok) return;
            const { revision } = await response.json();
            if (typeof revision !== 'string' || !revision) return;
            if (!baseline) baseline = revision;
            else if (revision !== baseline) {
                notice.hidden = false;
                window.clearInterval(timer);
            }
        } catch (_) { /* The next check can resume after a service restart. */ }
        finally { checking = false; }
    }

    const timer = window.setInterval(check, 15000);
    document.addEventListener('visibilitychange', check);
    window.addEventListener('focus', check);
    check();
})();
