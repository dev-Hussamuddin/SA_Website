for (const select of document.querySelectorAll('[data-submit]')) {
    select.addEventListener('change', () => select.form.requestSubmit());
}
document.querySelector('#scan-timetable')?.addEventListener('submit', () => {
    document.querySelector('[data-upload-screen]').hidden = true;
    document.querySelector('[data-progress]').hidden = false;
});
window.addEventListener('pageshow', () => {
    const upload = document.querySelector('[data-upload-screen]');
    if (upload) {
        upload.hidden = false;
        document.querySelector('[data-progress]').hidden = true;
    }
});
