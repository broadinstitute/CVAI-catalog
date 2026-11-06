(function () {
    const outputTemplate = document.getElementById('output-template');
    const metricRowTemplate = document.getElementById('metric-row-template');
    const outputsContainer = document.getElementById('outputs-container');
    const addOutputButton = document.getElementById('add-output-button');

    let outputIndex = 0;

    function fillTemplate(html, replacements) {
        let result = html;
        for (const [placeholder, value] of Object.entries(replacements)) {
            result = result.split(placeholder).join(value);
        }
        return result;
    }

    function addMetricRow(outputBlock, outputIdx) {
        const tbody = outputBlock.querySelector('.metrics-tbody');
        const metricIdx = tbody.children.length;

        const html = fillTemplate(metricRowTemplate.innerHTML, {
            '__OUTPUT_INDEX__': outputIdx,
            '__METRIC_INDEX__': metricIdx,
        });

        const wrapper = document.createElement('tbody');
        wrapper.innerHTML = html;
        const row = wrapper.firstElementChild;
        tbody.appendChild(row);

        row.querySelector('.remove-metric-button').addEventListener('click', function () {
            row.remove();
        });
    }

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
            renumberOutputs();
        });
        block.querySelector('.add-metric-button').addEventListener('click', function () {
            addMetricRow(block, idx);
        });

        // Every output starts with one metric row ready to fill in.
        addMetricRow(block, idx);
    }

    function renumberOutputs() {
        Array.from(outputsContainer.children).forEach(function (block, i) {
            block.querySelector('.output-block-header h3').textContent = 'Output ' + (i + 1);
        });
    }

    addOutputButton.addEventListener('click', addOutputBlock);
    addOutputBlock(); // start with one output block

    // ===== repeatable dataset blocks =====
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
            renumberDatasets();
        });

        const select = block.querySelector('.dataset-select');
        const newDatasetFields = block.querySelector('.new-dataset-fields');
        select.addEventListener('change', function () {
            newDatasetFields.hidden = select.value !== 'other';
        });
    }

    function renumberDatasets() {
        Array.from(datasetsContainer.children).forEach(function (block, i) {
            block.querySelector('.dataset-block-header h3').textContent = 'Dataset ' + (i + 1);
        });
    }

    addDatasetButton.addEventListener('click', addDatasetBlock);
    addDatasetBlock(); // start with one dataset block

    // A picked dataset needs at least one "Used for" role, otherwise the
    // server has nothing to link it as and drops it.
    document.getElementById('submit-form').addEventListener('submit', function (event) {
        for (const block of datasetsContainer.children) {
            const firstToggle = block.querySelector('.role-toggle');
            const hasDataset = block.querySelector('.dataset-select').value !== '';
            const hasRole = block.querySelector('.role-toggle:checked') !== null;

            firstToggle.setCustomValidity(hasDataset && !hasRole ? 'Select what this dataset was used for.' : '');
            if (!firstToggle.reportValidity()) {
                event.preventDefault();
                return;
            }
        }
    });
    datasetsContainer.addEventListener('change', function (event) {
        if (event.target.classList.contains('role-toggle')) {
            event.target.closest('.role-rows').querySelector('.role-toggle').setCustomValidity('');
        }
    });

    // "Model files are at the same URL as the code" checkbox behavior
    const sameSourceCheckbox = document.getElementById('same_source');
    const codeUrlInput = document.getElementById('code_url');
    const modelUrlInput = document.getElementById('model_url');

    function syncModelUrl() {
        if (sameSourceCheckbox.checked) {
            modelUrlInput.value = codeUrlInput.value;
            modelUrlInput.disabled = true;
        } else {
            modelUrlInput.disabled = false;
        }
    }

    sameSourceCheckbox.addEventListener('change', syncModelUrl);
    codeUrlInput.addEventListener('input', function () {
        if (sameSourceCheckbox.checked) {
            modelUrlInput.value = codeUrlInput.value;
        }
    });

    
    function model_avail(e) {
        id = document.querySelector('input[name="weights_public"]:checked').id

        if (id == 'weights_public_true_radio') {
            document.getElementsByClassName('weights-public-chunk')[0].style.display = 'inline'
            document.getElementsByClassName('weights-private-chunk')[0].style.display = 'none'
        
            document.getElementById('private_weight_just').value = ''
        }
        else {
            document.getElementsByClassName('weights-public-chunk')[0].style.display = 'none'
            document.getElementsByClassName('weights-private-chunk')[0].style.display = 'inline'

            document.getElementById('model_url').value = ''
            document.getElementById('license_id').selectedIndex = 0

            document.getElementById('same_source').checked = false
            document.getElementById('model_url').disabled = false
        }
    }

    document.getElementById('weights_public_true_radio').addEventListener('change', model_avail)
    document.getElementById('weights_public_false_radio').addEventListener('change', model_avail)
})();
