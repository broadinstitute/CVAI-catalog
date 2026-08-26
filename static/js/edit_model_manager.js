(function () {
    // Sidebar "jump to model ID" input - navigates straight to that model's
    // edit page on Enter, without going through the dashboard.
    const modelIdJumpInput = document.getElementById('model-id-jump-input');
    if (modelIdJumpInput) {
        // modelIdJumpInput.addEventListener('keydown', function (event) {
        //     if (event.key !== 'Enter') {
        //         return;
        //     }
        //     event.preventDefault();
        //     const targetId = parseInt(modelIdJumpInput.value, 10);
        //     if (!Number.isInteger(targetId) || targetId < 1) {
        //         return;
        //     }
        //     const template = modelIdJumpInput.getAttribute('data-url-template');
        //     window.location.href = template.replace('/0/edit', `/${targetId}/edit`);
        // });
        modelIdJumpInput.addEventListener('change', function (event) {
            const targetId = parseInt(modelIdJumpInput.value, 10);
            if (!Number.isInteger(targetId) || targetId < 1) {
                return;
            }
            const template = modelIdJumpInput.getAttribute('data-url-template');
            window.location.href = template.replace('/0/edit', `/${targetId}/edit`);
        })
    }

    // "Open in new tab" buttons next to code/model/paper URL fields - reads
    // the live input value rather than a fixed href, so it opens whatever
    // the admin has typed even before saving.
    document.querySelectorAll('.open-url-button').forEach(function (button) {
        button.addEventListener('click', function () {
            const input = button.previousElementSibling;
            const url = input ? input.value.trim() : '';
            if (url) {
                window.open(url, '_blank', 'noopener');
            }
        });
    });

    function fillTemplate(html, replacements) {
        let result = html;
        for (const [placeholder, value] of Object.entries(replacements)) {
            result = result.split(placeholder).join(value);
        }
        return result;
    }

    // A checked "remove/unlink/delete" checkbox greys out its block instead of
    // deleting it from the DOM - the hidden id fields still need to be
    // submitted so the backend knows what to delete.
    function wireRemoveCheckbox(checkbox) {
        checkbox.addEventListener('change', function () {
            const block = checkbox.closest('.dataset-block, .output-block, .metric-row');
            if (block) {
                block.classList.toggle('marked-for-removal', checkbox.checked);
            }
        });
    }
    document.querySelectorAll('.mark-remove-checkbox').forEach(wireRemoveCheckbox);

    const metricRowTemplate = document.getElementById('metric-row-template');

    function addMetricRow(tbody, prefix, index) {
        const html = fillTemplate(metricRowTemplate.innerHTML, {
            '__PREFIX__': prefix,
            '__METRIC_INDEX__': String(index),
        });

        const wrapper = document.createElement('tbody');
        wrapper.innerHTML = html;
        const row = wrapper.firstElementChild;
        tbody.appendChild(row);

        row.querySelector('.remove-metric-button').addEventListener('click', function () {
            row.remove();
        });
    }

    // ===== "Add metric row" on outputs the model already has =====
    // The index just needs to be unique within this output's 'newmetric<j>-'
    // fields, so it's read straight off the live row count each click rather
    // than tracked in a separate counter variable that could drift out of sync.
    document.querySelectorAll('.add-metric-button[data-existing-output-id]').forEach(function (button) {
        const outputId = button.getAttribute('data-existing-output-id');
        button.addEventListener('click', function () {
            const tbody = button.closest('.output-block').querySelector('.metrics-tbody');
            addMetricRow(tbody, `output-${outputId}-newmetric`, tbody.children.length);
        });
    });

    // ===== "Link another dataset" (brand new links, added client-side) =====
    const datasetTemplate = document.getElementById('dataset-template');
    const datasetsContainer = document.getElementById('datasets-container');
    const addDatasetButton = document.getElementById('add-dataset-button');
    let datasetIndex = 0;

    function addDatasetBlock() {
        const idx = datasetIndex;
        datasetIndex += 1;

        const html = fillTemplate(datasetTemplate.innerHTML, {
            '__DATASET_INDEX__': idx,
            '__DATASET_NUMBER__': String(datasetsContainer.children.length + 1),
        });

        const wrapper = document.createElement('div');
        wrapper.innerHTML = html;
        const block = wrapper.firstElementChild;
        datasetsContainer.appendChild(block);

        block.querySelector('.remove-dataset-button').addEventListener('click', function () {
            block.remove();
            renumberNewDatasets();
        });

        const select = block.querySelector('.dataset-select');
        const newDatasetFields = block.querySelector('.new-dataset-fields');
        select.addEventListener('change', function () {
            newDatasetFields.hidden = select.value !== 'other';
        });
    }

    function renumberNewDatasets() {
        Array.from(datasetsContainer.children).forEach(function (block, i) {
            block.querySelector('.dataset-block-header h3').textContent = 'New dataset link ' + (i + 1);
        });
    }

    if (addDatasetButton) {
        addDatasetButton.addEventListener('click', addDatasetBlock);
    }

    // ===== "Add another output" (brand new outputs, added client-side) =====
    const outputTemplate = document.getElementById('output-template');
    const outputsContainer = document.getElementById('outputs-container');
    const addOutputButton = document.getElementById('add-output-button');
    let outputIndex = 0;

    function addOutputBlock() {
        const idx = outputIndex;
        outputIndex += 1;

        const html = fillTemplate(outputTemplate.innerHTML, {
            '__OUTPUT_INDEX__': idx,
            '__OUTPUT_NUMBER__': String(outputsContainer.children.length + 1),
        });

        const wrapper = document.createElement('div');
        wrapper.innerHTML = html;
        const block = wrapper.firstElementChild;
        outputsContainer.appendChild(block);

        block.querySelector('.remove-output-button').addEventListener('click', function () {
            block.remove();
            renumberNewOutputs();
        });

        const tbody = block.querySelector('.metrics-tbody');
        block.querySelector('.add-metric-button').addEventListener('click', function () {
            addMetricRow(tbody, `newoutput-${idx}-metric`, tbody.children.length);
        });

        // Every new output starts with one metric row ready to fill in.
        addMetricRow(tbody, `newoutput-${idx}-metric`, tbody.children.length);
    }

    function renumberNewOutputs() {
        Array.from(outputsContainer.children).forEach(function (block, i) {
            block.querySelector('.output-block-header h3').textContent = 'New output ' + (i + 1);
        });
    }

    if (addOutputButton) {
        addOutputButton.addEventListener('click', addOutputBlock);
    }
})();
