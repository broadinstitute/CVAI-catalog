(function () {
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
