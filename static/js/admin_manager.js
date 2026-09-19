(function () {
    document.querySelectorAll('.section-toggle-button').forEach(function (button) {
        button.addEventListener('click', function () {
            const section = button.closest('.admin-section');
            const collapsed = section.classList.toggle('collapsed');
            button.querySelector('.material-symbols-outlined').textContent = collapsed ? 'expand_more' : 'expand_less';
            button.querySelector('.section-toggle-label').textContent = collapsed ? 'Show' : 'Hide';
        });
    });

    document.querySelectorAll('.toggle-details-button').forEach(function (button) {
        button.addEventListener('click', function () {
            button.closest('.pending-card').classList.toggle('expanded');
        });
    });

    document.querySelectorAll('.toggle-upload-button').forEach(function (button) {
        button.addEventListener('click', function () {
            const form = button.parentElement.nextElementSibling;
            form.classList.toggle('expanded');
        });
    });

    document.querySelectorAll('.reject-form').forEach(function (form) {
        form.addEventListener('submit', function (event) {
            if (!confirm('Reject this submission?')) {
                event.preventDefault();
            }
        });
    });
})();
