document.addEventListener('DOMContentLoaded', () => {
    console.log('hi')
    console.log(window.innerWidth)
    filters = document.getElementsByClassName('filter')

    form = document.getElementById('filters-form')

    for (i = 0; i < filters.length; i++) {
        filter = filters[i]
        filter.addEventListener('change', (e) => {
            if (window.innerWidth >= 900) {
                // this is to check if the screen is small,
                // therefore the filters show as a full page popup. 
                // we only want to trigger the submit when that
                // popup is closed, which is done below
                form.submit()
            } else {
                target = e.currentTarget
                val = target.value
                console.log(val)

                if (val != 0) {
                    console.log(target.id)
                    resetButton = document.getElementById('reset-button-' + target.id)
                    console.log('reset-button-' + target.id)
                    resetButton.style.display = 'flex'
                    // resetButton.href = '#'
                }
            }
        })
    }


    sliders = document.getElementsByClassName('slider')

    for (i = 0; i < sliders.length; i++) {
        slider = sliders[i]
        slider.addEventListener('change', (e) => {
            if (window.innerWidth >= 900) {
                // this is to check if the screen is small,
                // therefore the filters show as a full page popup. 
                // we only want to trigger the submit when that
                // popup is closed, which is done below
                form.submit()
            }
        })

        // Mobile: the form only submits when the filter menu closes, so show/hide the
        // subject-count warning live (same rule as the server: shown whenever either
        // input differs from its default min/max).
        if (slider.name.startsWith('subjects_')) {
            slider.addEventListener('input', (e) => {
                if (window.innerWidth >= 900) return
                const container = e.currentTarget.closest('.slider-container')
                const warning = container.nextElementSibling
                if (!warning || !warning.classList.contains('subject-count-warning-container')) return

                const changed = Array.from(container.querySelectorAll('input.slider')).some(
                    (inp) => inp.value !== '' && Number(inp.value) !== Number(inp.name.endsWith('_min') ? inp.min : inp.max)
                )
                warning.style.display = changed ? '' : 'none'
            })
        }
    }

    console.log(document.getElementById('reset-button-modality'))

    radios = document.getElementsByClassName('primary-filter-radio')

    for (i = 0; i < radios.length; i++) {
        radios[i].addEventListener('change', (e) => {
            if (e.currentTarget.checked && window.innerWidth >= 900) {
                form.submit()
            }
        })
    }

    // force all text inputs to submit on enter (outdated)
    // textInputFilters = document.getElementsByClassName('textinput-submit-on-enter')
    // for (i = 0; i < textInputFilters.length; i++) {
    //     inp = textInputFilters[i]


    // }


    // button to show/hide mobile menu
    menuButton = document.getElementsByClassName('open-filters-menu-button-container')[0]
    menuButton.addEventListener('click', () => {
        sidebar = document.getElementsByClassName('sidebar')[0]
        if (sidebar.classList.contains('visible')) { 
            // if we're closing the popup, submit filters form
            document.getElementById('filters-form').submit()
        } else {
            sidebar.classList.add('visible')
        }
    })

    resetButtons = document.getElementsByClassName('reset-filter-container')
    for (i = 0; i < resetButtons.length; i++) {
        resetButtons[i].addEventListener('click', (e) => {
            if (window.innerWidth < 900) {
                e.preventDefault()

                tar = e.currentTarget
                id = tar.id.replace('reset-button-', '')

                select = document.getElementById(id)
                select.value = 0

                tar.style.display = 'none'
            }
        })
    }

    document.getElementsByClassName('submit-filters-button')[0].addEventListener('click', () => {
        document.getElementById('filters-form').submit()
    })
})

// document.addEventListener('resize', () => {
//     if (window.innerWidth < 900) {
//         resetButtons = document.getElementsByClassName('reset-filter-container')
//         for (i = 0; i < resetButtons.length; i++) {
//             resetButtons[i].href = '#'
//         }
//     } else {
//         resetButtons = document.getElementsByClassName('reset-filter-container')
//         for (i = 0; i < resetButtons.length; i++) {
//             resetButtons[i].href = '#'
//         }
//     }
// })