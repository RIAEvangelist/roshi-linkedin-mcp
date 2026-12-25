(function () {
  var SUPPORTED = ["en", "es", "fr", "de", "ja", "ko", "zh", "ar", "pt", "hi"];
  var DICT = {
    en: {
      skip_main: "Skip to main content",
      nav_overview: "Overview",
      nav_surfaces: "Surfaces & Bridge",
      nav_tools: "Tools & CLI",
      nav_security: "Privacy & Safety",
      nav_github: "GitHub",
      lang_label: "Language",
      nav_toggle_label: "Toggle navigation menu"
    },
    es: {
      skip_main: "Saltar al contenido principal",
      nav_overview: "Resumen",
      nav_surfaces: "Superficies y Puente",
      nav_tools: "Herramientas y CLI",
      nav_security: "Privacidad y Seguridad",
      nav_github: "GitHub",
      lang_label: "Idioma",
      nav_toggle_label: "Alternar menú de navegación"
    },
    fr: {
      skip_main: "Aller au contenu principal",
      nav_overview: "Aperçu",
      nav_surfaces: "Surfaces et Pont",
      nav_tools: "Outils et CLI",
      nav_security: "Confidentialité et Sécurité",
      nav_github: "GitHub",
      lang_label: "Langue",
      nav_toggle_label: "Basculer le menu de navigation"
    },
    de: {
      skip_main: "Direkt zum Hauptinhalt",
      nav_overview: "Übersicht",
      nav_surfaces: "Bereiche & Bridge",
      nav_tools: "Tools & CLI",
      nav_security: "Datenschutz & Sicherheit",
      nav_github: "GitHub",
      lang_label: "Sprache",
      nav_toggle_label: "Navigationsmenü umschalten"
    },
    ja: {
      skip_main: "メインコンテンツへ移動",
      nav_overview: "概要",
      nav_surfaces: "サーフェスとBridge",
      nav_tools: "ツールとCLI",
      nav_security: "プライバシーと安全",
      nav_github: "GitHub",
      lang_label: "言語",
      nav_toggle_label: "ナビゲーションを開く"
    },
    ko: {
      skip_main: "본문으로 건너뛰기",
      nav_overview: "개요",
      nav_surfaces: "영역 및 브리지",
      nav_tools: "도구 및 CLI",
      nav_security: "개인정보 및 안전",
      nav_github: "GitHub",
      lang_label: "언어",
      nav_toggle_label: "탐색 메뉴 전환"
    },
    zh: {
      skip_main: "跳到主要内容",
      nav_overview: "概览",
      nav_surfaces: "板块与桥接",
      nav_tools: "工具与CLI",
      nav_security: "隐私与安全",
      nav_github: "GitHub",
      lang_label: "语言",
      nav_toggle_label: "切换导航菜单"
    },
    ar: {
      skip_main: "تخطي إلى المحتوى الرئيسي",
      nav_overview: "نظرة عامة",
      nav_surfaces: "المساحات والجسر",
      nav_tools: "الأدوات وCLI",
      nav_security: "الخصوصية والأمان",
      nav_github: "GitHub",
      lang_label: "اللغة",
      nav_toggle_label: "تبديل قائمة التنقل"
    },
    pt: {
      skip_main: "Ir para o conteúdo principal",
      nav_overview: "Visão Geral",
      nav_surfaces: "Superfícies e Ponte",
      nav_tools: "Ferramentas e CLI",
      nav_security: "Privacidade e Segurança",
      nav_github: "GitHub",
      lang_label: "Idioma",
      nav_toggle_label: "Alternar menu de navegação"
    },
    hi: {
      skip_main: "मुख्य सामग्री पर जाएं",
      nav_overview: "अवलोकन",
      nav_surfaces: "सतहें और ब्रिज",
      nav_tools: "टूल और CLI",
      nav_security: "गोपनीयता और सुरक्षा",
      nav_github: "GitHub",
      lang_label: "भाषा",
      nav_toggle_label: "नेविगेशन मेनू टॉगल करें"
    }
  };

  function normLoc(tag) {
    if (!tag) return "";
    var raw = String(tag).trim().replace(/_/g, "-");
    try {
      if (typeof Intl !== "undefined" && typeof Intl.Locale === "function") {
        var lang = new Intl.Locale(raw).language.toLowerCase();
        if (SUPPORTED.indexOf(lang) !== -1) return lang;
      }
    } catch (_) {}
    var base = raw.split("-")[0].toLowerCase();
    return SUPPORTED.indexOf(base) !== -1 ? base : "";
  }

  function detectLocale() {
    try {
      var q = normLoc(new URLSearchParams(window.location.search || "").get("lang"));
      if (q) return q;
    } catch (_) {}
    try {
      var saved = normLoc(localStorage.getItem("roshi_locale"));
      if (saved) return saved;
    } catch (_) {}
    var langs = [];
    if (Array.isArray(navigator.languages)) langs = langs.concat(navigator.languages);
    if (navigator.language) langs.push(navigator.language);
    for (var i = 0; i < langs.length; i++) {
      var hit = normLoc(langs[i]);
      if (hit) return hit;
    }
    return "en";
  }

  function applyLocale(code, announce) {
    var loc = normLoc(code) || "en";
    var pack = DICT[loc] || DICT.en;
    document.documentElement.lang = loc;
    document.documentElement.dir = loc === "ar" ? "rtl" : "ltr";
    var nodes = document.querySelectorAll("[data-i18n]");
    for (var i = 0; i < nodes.length; i++) {
      var key = nodes[i].getAttribute("data-i18n");
      if (key && pack[key]) nodes[i].textContent = pack[key];
    }
    var sel = document.getElementById("site-lang-select");
    if (sel) sel.value = loc;
    var toggle = document.getElementById("nav-toggle");
    if (toggle && pack.nav_toggle_label) toggle.setAttribute("aria-label", pack.nav_toggle_label);
    if (announce) {
      var live = document.getElementById("site-live-status");
      if (live) live.textContent = (pack.lang_label || "Language") + ": " + loc;
    }
  }

  function initNav() {
    var toggle = document.getElementById("nav-toggle");
    var links = document.getElementById("nav-links");
    if (!toggle || !links) return;
    function setOpen(open) {
      links.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    }
    toggle.addEventListener("click", function () {
      setOpen(!links.classList.contains("open"));
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && links.classList.contains("open")) {
        setOpen(false);
        toggle.focus();
      }
    });
    document.addEventListener("click", function (ev) {
      if (links.classList.contains("open") && !links.contains(ev.target) && !toggle.contains(ev.target)) {
        setOpen(false);
      }
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 760) setOpen(false);
    });
  }

  applyLocale(detectLocale(), false);
  var sel = document.getElementById("site-lang-select");
  if (sel) {
    sel.addEventListener("change", function () {
      applyLocale(sel.value, true);
      try { localStorage.setItem("roshi_locale", sel.value); } catch (_) {}
    });
  }
  initNav();
})();
