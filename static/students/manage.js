const level = document.querySelector('#id_level');
const group = document.querySelector('#id_class_group');
if (level && group) {
    function filterGroups() {
        for (const option of group.options) {
            option.hidden = !!option.dataset.level && option.dataset.level !== level.value;
            option.disabled = option.hidden;
        }
        if (group.selectedOptions[0]?.disabled) group.value = '';
    }
    level.addEventListener('change', filterGroups);
    filterGroups();
}
for (const link of document.querySelectorAll('[data-edit-row]')) {
    link.addEventListener('click', () => { document.querySelector(link.hash).open = true; });
}
const drop = document.querySelector('.drop-area');
if (drop) {
    drop.addEventListener('dragover', event => event.preventDefault());
    drop.addEventListener('drop', event => {
        event.preventDefault();
        drop.querySelector('input[type=file]').files = event.dataTransfer.files;
    });
}
for (const form of document.querySelectorAll('details form')) {
    form.addEventListener('input', () => {
        document.querySelector('button[value=confirm]').disabled = true;
    });
}
