(function () {
  function parseQuery(text) {
    var lines = (text || "").replace(/\r\n/g, "\n").split("\n");
    var rows = [];
    lines.forEach(function (line) {
      if (line === "") {
        return;
      }
      var idx = line.indexOf("#");
      if (idx === -1) {
        rows.push({ header: line, expression: line });
      } else {
        rows.push({ header: line.slice(0, idx), expression: line.slice(idx + 1) });
      }
    });
    return rows;
  }

  function serializeRows(rows) {
    return rows
      .filter(function (row) {
        return row.header !== "" || row.expression !== "";
      })
      .map(function (row) {
        var header = row.header || "";
        var expression = row.expression || "";
        if (header === expression) {
          return expression;
        }
        return header + "#" + expression;
      })
      .join("\n");
  }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (key) {
      if (key === "className") {
        node.className = attrs[key];
      } else if (key === "text") {
        node.textContent = attrs[key];
      } else if (key === "type" || key === "value" || key === "placeholder" || key === "colspan") {
        node.setAttribute(key, attrs[key]);
      } else if (key.indexOf("data-") === 0) {
        node.setAttribute(key, attrs[key]);
      } else {
        node[key] = attrs[key];
      }
    });
    (children || []).forEach(function (child) {
      node.appendChild(child);
    });
    return node;
  }

  function friendlyLabel(path) {
    var raw = (path || "");
    if (raw.indexOf("obj.") === 0) {
      raw = raw.slice(4);
    }
    return raw
      .split(".")
      .map(function (part) {
        return part
          .replace(/_/g, " ")
          .replace(/\b\w/g, function (c) { return c.toUpperCase(); });
      })
      .join(" >> ");
  }

  function defaultHeader(pathOrLabel) {
    var raw = (pathOrLabel || "");
    if (raw.indexOf("obj.") === 0) {
      raw = raw.slice(4);
    }
    return raw
      .split(".")
      .filter(function (part) { return part !== ""; })
      .map(function (part) {
        return part.replace(/_/g, " ").replace(/\b\w/g, function (c) { return c.toUpperCase(); });
      })
      .join(" ");
  }

  function initBuilder(root) {
    var textarea = root.querySelector(".export-builder-source");
    var tbody = root.querySelector(".export-builder-rows");
    var addButton = root.querySelector(".export-builder-add");
    var previewButton = root.querySelector(".export-builder-preview");
    var previewOutput = root.querySelector(".export-builder-preview-output");
    var fieldList = root.querySelector(".export-builder-field-list");
    var fieldFilter = root.querySelector(".export-builder-field-filter");
    var previewUrl = root.getAttribute("data-preview-url");
    if (!textarea || !tbody) {
      return;
    }

    function sync() {
      var rows = [];
      tbody.querySelectorAll("tr[data-row]").forEach(function (tr) {
        rows.push({
          header: tr.querySelector(".export-builder-header").value,
          expression: tr.querySelector(".export-builder-expression").value,
        });
      });
      textarea.value = serializeRows(rows);
    }

    var draggedRow = null;

    function clearDropTargets() {
      tbody.querySelectorAll("tr.export-builder-drop-before, tr.export-builder-drop-after").forEach(function (row) {
        row.classList.remove("export-builder-drop-before");
        row.classList.remove("export-builder-drop-after");
      });
    }

    function addRow(row) {
      row = row || { header: "", expression: "" };
      var dragHandle = el("button", { type: "button", className: "export-builder-drag-handle", text: "↕" });
      dragHandle.setAttribute("title", "Drag to reorder");
      dragHandle.setAttribute("aria-label", "Drag to reorder");
      var headerInput = el("input", { type: "text", className: "vTextField export-builder-header", value: row.header, placeholder: "Header" });
      var expressionInput = el("input", { type: "text", className: "vTextField export-builder-expression", value: row.expression, placeholder: "{{ obj.field }}" });
      var up = el("button", { type: "button", className: "button export-builder-up", text: "Up" });
      var down = el("button", { type: "button", className: "button export-builder-down", text: "Down" });
      var remove = el("button", { type: "button", className: "button export-builder-remove", text: "Remove" });
      var tr = el("tr", { "data-row": "1" }, [
        el("td", { className: "export-builder-cell-handle" }, [dragHandle, document.createTextNode(" "), headerInput]),
        el("td", {}, [expressionInput]),
        el("td", {}, [up, document.createTextNode(" "), down, document.createTextNode(" "), remove]),
      ]);

      dragHandle.draggable = true;
      dragHandle.addEventListener("dragstart", function (e) {
        draggedRow = tr;
        tr.classList.add("export-builder-dragging");
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", "");
        }
      });
      dragHandle.addEventListener("dragend", function () {
        tr.classList.remove("export-builder-dragging");
        clearDropTargets();
        draggedRow = null;
      });

      tr.addEventListener("dragover", function (e) {
        if (!draggedRow || draggedRow === tr) {
          return;
        }
        e.preventDefault();
        clearDropTargets();
        var rect = tr.getBoundingClientRect();
        var after = (e.clientY - rect.top) > (rect.height / 2);
        tr.classList.add(after ? "export-builder-drop-after" : "export-builder-drop-before");
      });
      tr.addEventListener("dragleave", function () {
        tr.classList.remove("export-builder-drop-before");
        tr.classList.remove("export-builder-drop-after");
      });
      tr.addEventListener("drop", function (e) {
        if (!draggedRow || draggedRow === tr) {
          return;
        }
        e.preventDefault();
        var rect = tr.getBoundingClientRect();
        var after = (e.clientY - rect.top) > (rect.height / 2);
        if (after) {
          tbody.insertBefore(draggedRow, tr.nextSibling);
        } else {
          tbody.insertBefore(draggedRow, tr);
        }
        clearDropTargets();
        sync();
      });

      [headerInput, expressionInput].forEach(function (input) {
        input.addEventListener("input", sync);
      });
      up.addEventListener("click", function () {
        if (tr.previousElementSibling) {
          tbody.insertBefore(tr, tr.previousElementSibling);
          sync();
        }
      });
      down.addEventListener("click", function () {
        if (tr.nextElementSibling) {
          tbody.insertBefore(tr.nextElementSibling, tr);
          sync();
        }
      });
      remove.addEventListener("click", function () {
        tr.remove();
        sync();
      });

      tbody.appendChild(tr);
      return tr;
    }

    var initialRows = parseQuery(textarea.value);
    if (initialRows.length === 0) {
      initialRows.push({ header: "", expression: "" });
    }
    initialRows.forEach(addRow);
    sync();

    addButton.addEventListener("click", function () {
      addRow({ header: "", expression: "" });
      sync();
    });

    function relativeLabel(path, root) {
      var raw = path || "";
      if (root && raw.indexOf(root + ".") === 0) {
        raw = raw.slice(root.length + 1);
      } else if (root && raw === root) {
        raw = "";
      } else if (raw.indexOf("obj.") === 0) {
        raw = raw.slice(4);
      }
      return raw
        .split(".")
        .filter(function (part) { return part !== ""; })
        .map(function (part) {
          return part
            .replace(/_/g, " ")
            .replace(/\b\w/g, function (c) { return c.toUpperCase(); });
        })
        .join(" >> ");
    }

    function renderFields(filterText) {
      if (!fieldList) {
        return;
      }
      var fields = [];
      try {
        fields = JSON.parse(fieldList.getAttribute("data-fields") || "[]");
      } catch (e) {
        fields = [];
      }
      var needle = (filterText || "").toLowerCase();
      fieldList.innerHTML = "";

      function matches(field, root) {
        var path = (field.path || "").toLowerCase();
        var label = relativeLabel(field.path || "", root).toLowerCase();
        return !needle || path.indexOf(needle) !== -1 || label.indexOf(needle) !== -1;
      }

      function addFieldButton(container, field, depth) {
        var path = field.path || "";
        var display = field.label || field.path || path;
        var label = relativeLabel(display, field._root || "");
        var parts = label.split(" >> ");
        var leafLabel = parts[parts.length - 1] || label || path;
        var button = el("button", { type: "button", className: "export-builder-field", text: leafLabel });
        button.setAttribute("title", path);
        button.addEventListener("click", function () {
          addRow({ header: defaultHeader(display), expression: "{{ " + path + " }}" });
          sync();
        });
        var children = [button];
        if (field.example !== undefined && field.example !== "") {
          children.push(document.createTextNode(" "));
          children.push(el("em", { className: "export-builder-field-example", text: "(" + field.example + ")" }));
        }
        var item = el("div", { className: "export-builder-field-item" }, children);
        container.appendChild(item);
      }

      function addGroup(title, items, root, showWhenEmpty) {
        var visible = items.filter(function (field) { return matches(field, root); });
        if (!visible.length && !showWhenEmpty) {
          return;
        }
        var group = el("div", { className: "export-builder-field-group" });
        var container = el("div", { className: "export-builder-field-items" });
        var toggle = el("button", {
          type: "button",
          className: "export-builder-toggle export-builder-group-toggle",
          text: "▸ " + title,
        });
        container.style.display = "none";
        toggle.addEventListener("click", function () {
          var collapsed = container.style.display === "none";
          container.style.display = collapsed ? "" : "none";
          toggle.textContent = (collapsed ? "▾ " : "▸ ") + title;
        });
        group.appendChild(toggle);
        if (!visible.length) {
          container.appendChild(el("div", { className: "export-builder-field-empty", text: "No keys found in sample record." }));
        } else {
          // build tree
          var tree = {};
          visible.forEach(function (field) {
            field._root = root;
            var display = (field.label || field.path || "");
            var rel = display;
            if (root && rel.indexOf(root + ".") === 0) {
              rel = rel.slice(root.length + 1);
            } else if (rel.indexOf("obj.") === 0) {
              rel = rel.slice(4);
            }
            var parts = rel.split(".").filter(function (p) { return p !== ""; });
            var node = tree;
            parts.forEach(function (part, idx) {
              if (!node[part]) {
                node[part] = { __children: {}, __field: null, __label: part.replace(/_/g, " ").replace(/\b\w/g, function (c) { return c.toUpperCase(); }) };
              }
              if (idx === parts.length - 1) {
                node[part].__field = field;
              }
              node = node[part].__children;
            });
          });

          function renderNode(nodeMap, depth, parentContainer) {
            Object.keys(nodeMap).forEach(function (key) {
              var node = nodeMap[key];
              var hasChildren = Object.keys(node.__children).length > 0;
              if (node.__field && !hasChildren) {
                addFieldButton(parentContainer, node.__field, depth);
              } else {
                var childrenContainer = el("div", { className: "export-builder-children" });
                childrenContainer.style.paddingLeft = "16px";
                var toggle = el("button", {
                  type: "button",
                  className: "export-builder-toggle",
                  text: "▸ " + node.__label,
                });
                childrenContainer.style.display = "none";
                toggle.addEventListener("click", function () {
                  var collapsed = childrenContainer.style.display === "none";
                  childrenContainer.style.display = collapsed ? "" : "none";
                  toggle.textContent = (collapsed ? "▾ " : "▸ ") + node.__label;
                });
                parentContainer.appendChild(toggle);
                if (node.__field) {
                  addFieldButton(childrenContainer, node.__field, 0);
                }
                renderNode(node.__children, 0, childrenContainer);
                parentContainer.appendChild(childrenContainer);
              }
            });
          }

          renderNode(tree, 0, container);
        }
        group.appendChild(container);
        fieldList.appendChild(group);
      }

      var jsonRoots = [
        { root: "obj.payload", title: "Payload" },
        { root: "obj.extra_data", title: "Extra Data" },
        { root: "obj.parent.payload", title: "Parent Payload" },
      ];
      var grouped = {};
      jsonRoots.forEach(function (cfg) { grouped[cfg.root] = []; });
      var recordFields = [];
      var instructionFields = [];

      fields.forEach(function (field) {
        var path = field.path || "";
        var matchedRoot = null;
        jsonRoots.forEach(function (cfg) {
          if (path.indexOf(cfg.root + ".") === 0) {
            matchedRoot = cfg.root;
          }
        });
        if (matchedRoot) {
          grouped[matchedRoot].push(field);
          return;
        }
        if (path.indexOf("obj.parent.") === 0) {
          instructionFields.push(field);
        } else {
          recordFields.push(field);
        }
      });

      addGroup("Record", recordFields, "obj", false);
      addGroup("Instruction", instructionFields, "obj.parent", false);
      jsonRoots.forEach(function (cfg) {
        addGroup(cfg.title, grouped[cfg.root], cfg.root, true);
      });
    }

    renderFields("");
    if (fieldFilter) {
      fieldFilter.addEventListener("input", function () {
        renderFields(fieldFilter.value);
      });
    }

    if (previewButton && previewOutput) {
      previewButton.addEventListener("click", function () {
        sync();
        if (!previewUrl) {
          previewOutput.textContent = "Preview is available from the payment instruction builder.";
          return;
        }
        previewOutput.textContent = "Loading preview...";
        var formData = new FormData();
        formData.append("action", "preview");
        formData.append("query", textarea.value);
        var form = root.closest("form");
        if (form) {
          ["config_key", "header", "delimiter", "quotechar", "quoting", "escapechar"].forEach(function (name) {
            var input = form.querySelector("[name=" + name + "]");
            if (!input) {
              return;
            }
            if (input.type === "checkbox") {
              if (input.checked) {
                formData.append(name, "on");
              }
            } else {
              formData.append(name, input.value);
            }
          });
        }
        var csrf = root.querySelector("input[name=csrfmiddlewaretoken]") || (form && form.querySelector("input[name=csrfmiddlewaretoken]")) || document.querySelector("input[name=csrfmiddlewaretoken]");
        if (csrf) {
          formData.append("csrfmiddlewaretoken", csrf.value);
        }
        fetch(previewUrl, {
          method: "POST",
          body: formData,
          credentials: "same-origin",
          headers: { "X-Requested-With": "XMLHttpRequest" },
        })
          .then(function (response) {
            return response.json().then(function (data) {
              return { ok: response.ok, data: data };
            });
          })
          .then(function (result) {
            previewOutput.innerHTML = "";
            if (!result.ok) {
              previewOutput.appendChild(el("p", { className: "errornote", text: result.data.error || "Preview failed." }));
              return;
            }
            var data = result.data;
            if (!data.rows || data.rows.length === 0) {
              previewOutput.appendChild(el("p", { text: data.message || "No sample records found for this template scope." }));
              return;
            }
            var table = el("table", { className: "listing export-builder-preview-table" });
            var thead = el("thead");
            var headRow = el("tr");
            (data.headers || []).forEach(function (header) {
              headRow.appendChild(el("th", { text: header }));
            });
            thead.appendChild(headRow);
            table.appendChild(thead);
            var body = el("tbody");
            data.rows.forEach(function (row) {
              var tr = el("tr");
              row.forEach(function (cell) {
                tr.appendChild(el("td", { text: cell }));
              });
              body.appendChild(tr);
            });
            table.appendChild(body);
            previewOutput.appendChild(table);
          })
          .catch(function (err) {
            previewOutput.innerHTML = "";
            previewOutput.appendChild(el("p", { className: "errornote", text: "Preview failed: " + err }));
          });
      });
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".export-builder").forEach(initBuilder);
  });
})();
