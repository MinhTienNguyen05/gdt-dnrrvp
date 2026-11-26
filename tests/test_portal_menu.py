from scrapy.http import HtmlResponse

from dnrrvp.spiders.portal_menu import HOME, form_fields, menu_targets, result_columns, table_data


def test_portal_inventory_preserves_menu_groups_and_table_cells():
    page = HtmlResponse(
        HOME,
        encoding="utf-8",
        body=b"""
        <ul id="menu"><li><a href="#">Invoices</a><ul>
          <li><a href="/tc1hd.html">Single</a></li>
          <li><a href="/tc1hd.html">Same destination</a></li>
          <li><a href="/dnrrvp.html">Existing spider</a></li>
          <li><a href="https://example.com/">External</a></li>
        </ul></li></ul>
        <label for="number">Invoice number</label><input id="number" name="number">
        <input type="hidden" name="token" value="private">
        <table><thead><tr><th colspan="2">Details</th></tr></thead>
        <tbody><tr><td>A</td><td><a href="/view.html">B</a></td></tr></tbody></table>
        <script>
        grid_colmodels_code.name = "code";
        grid_colmodels_code.jsonmap = "the_code";
        grid_colmodels_code.hidden = true;
        grid_colnames.push("Code");
        grid_colmodels.push(grid_colmodels_code);
        </script>
    """,
    )
    assert menu_targets(page) == {
        "https://tracuuhoadon.gdt.gov.vn/tc1hd.html": [
            "Invoices / Same destination",
            "Invoices / Single",
        ]
    }
    assert [field["name"] for field in form_fields(page)] == ["number"]
    rows = table_data(page.css("table")[0])["rows"]
    assert rows[0][0]["attributes"]["colspan"] == "2"
    assert rows[1][1]["links"] == ["/view.html"]
    assert result_columns(page) == {
        "grid": [{"label": "Code", "name": "code", "jsonmap": "the_code", "hidden": True}]
    }
