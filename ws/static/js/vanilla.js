function getSortContents(element) {
    return element.getAttribute("data-sort-value") || element.textContent.trim();
}

document.querySelectorAll('table').forEach((table, _tableIndex) => {
  table.querySelectorAll('th.sortable').forEach((header, colIndex) => {
    let ascending = true;

    header.addEventListener('click', () => {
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
