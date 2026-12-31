function getSortContents(element) {
    return element.getAttribute("data-sort-value") || element.textContent.trim();
}

document.querySelectorAll('table').forEach((table) => {
  const headers = table.querySelectorAll('th.sortable');

  function resetAllSortIndicators() {
    headers.forEach((header) => {
      header.classList.remove("sort-ascending", "sort-descending");
    });
  }

  headers.forEach((header, colIndex) => {
    let ascending = true;

    header.addEventListener('click', () => {
      resetAllSortIndicators();
      header.classList.add(ascending ? "sort-ascending" : "sort-descending");
      const tbody = table.querySelector('tbody');
      const rows = Array.from(tbody.querySelectorAll('tr'));

      // TODO: Always sort blank contents last?
      rows.sort((rowA, rowB) => {
        const cellA = getSortContents(rowA.children[colIndex]);
        const cellB = getSortContents(rowB.children[colIndex]);

        // Sort any numbers numerically
        const comparison = cellA.localeCompare(cellB, undefined, { numeric: true });
        return ascending ? comparison : -comparison;
      });

      ascending = !ascending;
      tbody.append(...rows);
    });
  });
});
