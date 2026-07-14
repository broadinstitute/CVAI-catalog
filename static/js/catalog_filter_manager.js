document.addEventListener('DOMContentLoaded', () => {
    console.log('hi')
    filters = document.getElementsByClassName('filter')

    form = document.getElementById('filters-form')

    for (i = 0; i < filters.length; i++) {
        filter = filters[i]
        filter.addEventListener('change', () => {
            form.submit()
        })
    }
})