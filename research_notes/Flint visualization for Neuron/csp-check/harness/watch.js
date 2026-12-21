window.__v = [];
document.addEventListener('securitypolicyviolation', (e) => {
  window.__v.push({ dir: e.effectiveDirective, blocked: e.blockedURI, sample: e.sample, src: (e.sourceFile || '').split('/').pop() + ':' + e.lineNumber });
});
window.addEventListener('error', (e) => { (window.__err ||= []).push(String(e.message)); });
window.addEventListener('unhandledrejection', (e) => { (window.__err ||= []).push(String(e.reason && e.reason.message || e.reason)); });
