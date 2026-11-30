const toggle = document.querySelector('[data-toggle]');
if (toggle) {
    toggle.addEventListener('click', () => {
        const field = document.getElementById('pw');
        const show = field.type === 'password';
        field.type = show ? 'text' : 'password';
        toggle.textContent = show ? '[Hide]' : '[Show]';
        toggle.setAttribute('aria-pressed', String(show));
    });
}
document.querySelector('[data-date]')?.addEventListener('change', event => event.target.form.requestSubmit());
