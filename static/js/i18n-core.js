(function(){
    const KEY = 'studio_lang';
    const DEFAULT_LANG = 'zh';
    const dict = { zh: {}, en: {} };
    let appliedLanguage = '';

    function lang(){
        return localStorage.getItem(KEY) || DEFAULT_LANG;
    }

    function normalizeEntry(key, entry){
        if(entry && typeof entry === 'object' && !Array.isArray(entry) && ('zh' in entry || 'en' in entry)){
            return {
                zh: entry.zh == null ? (entry.en == null ? key : String(entry.en)) : String(entry.zh),
                en: entry.en == null ? (entry.zh == null ? key : String(entry.zh)) : String(entry.en),
            };
        }
        const value = entry == null ? key : String(entry);
        return { zh: value, en: value };
    }

    function register(bundle){
        if(!bundle || typeof bundle !== 'object') return;
        appliedLanguage = '';
        if(bundle.zh || bundle.en){
            Object.assign(dict.zh, bundle.zh || {});
            Object.assign(dict.en, bundle.en || {});
            return;
        }
        Object.entries(bundle).forEach(([key, entry]) => {
            const normalized = normalizeEntry(key, entry);
            dict.zh[key] = normalized.zh;
            dict.en[key] = normalized.en;
        });
    }

    function t(key){
        const current = lang();
        return dict[current]?.[key] || dict[DEFAULT_LANG]?.[key] || key;
    }

    function apply(root=document){
        root.querySelectorAll('[data-i18n]').forEach(el => {
            const translated = t(el.dataset.i18n);
            if(translated !== el.dataset.i18n) el.textContent = translated;
        });
        root.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            const translated = t(el.dataset.i18nPlaceholder);
            if(translated !== el.dataset.i18nPlaceholder) el.setAttribute('placeholder', translated);
        });
        root.querySelectorAll('[data-i18n-title]').forEach(el => {
            const translated = t(el.dataset.i18nTitle);
            if(translated !== el.dataset.i18nTitle) el.setAttribute('title', translated);
        });
        root.documentElement?.setAttribute('lang', lang() === 'en' ? 'en' : 'zh-CN');
        if(root === document) appliedLanguage = lang();
        window.dispatchEvent(new CustomEvent('studio-lang-change', { detail:{ lang:lang() } }));
    }

    function set(next){
        const requested = next === 'en' ? 'en' : 'zh';
        // The parent sends its language on every tab activation. Other frames
        // share localStorage but may still be displaying the previous language.
        if(appliedLanguage === requested && lang() === requested) return;
        localStorage.setItem(KEY, requested);
        apply();
    }

    function toggle(){
        set(lang() === 'en' ? 'zh' : 'en');
    }

    function entries(){
        return JSON.parse(JSON.stringify(dict));
    }

    window.StudioI18n = { t, apply, set, toggle, lang, register, entries };
    document.addEventListener('DOMContentLoaded', () => apply());
})();
