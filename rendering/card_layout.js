// Evaluated in the rendered document, after MathJax, highlighting and fonts.
({height, maxHeight, maxPages, showNumbers, assignments}) => {
    const root = document.querySelector(".content");
    if (!root || root === document.body || root.parentElement === document.body) return null;
    const card = root.parentElement;
    const rect = el => el.getBoundingClientRect();

    // Break at real text boundaries, never inside a highlighted token's markup
    // or a MathJax tree. Range.cloneContents retains partially selected spans.
    function textParts(block) {
        const code = block.matches("pre") && block.querySelector(":scope > code");
        const source = code || block;
        const ends = [[source, 0]];
        const breaks = new Set();
        const graphemes = new Intl.Segmenter(undefined, {granularity: "grapheme"});
        function scan(parent) {
            Array.from(parent.childNodes).forEach((node, index) => {
                if (node.nodeType === Node.TEXT_NODE) {
                    const text = node.data;
                    if (code) {
                        for (const m of text.matchAll(/\n/g)) ends.push([node, m.index + 1]);
                    } else {
                        for (const g of graphemes.segment(text)) {
                            ends.push([node, g.index + g.segment.length]);
                            if (/[。！？；，、.!?;\s]/u.test(g.segment)) breaks.add(ends.length - 1);
                        }
                    }
                } else if (node.nodeType === Node.ELEMENT_NODE) {
                    if (node.matches("br, img, svg, .astr-math-inline, .astr-math-block, mjx-container")) {
                        ends.push([parent, index + 1]);
                    } else {
                        scan(node);
                    }
                }
            });
        }
        scan(source);
        if (ends.length > 1 && (!code || source.textContent.endsWith("\n"))) ends.pop();
        ends.push([source, source.childNodes.length]);

        return {count: ends.length - 1, breaks, fragment(start, stop) {
            const range = document.createRange();
            range.setStart(...ends[start]);
            range.setEnd(...ends[stop]);
            let content = range.cloneContents();
            // A range wholly inside one token does not clone its ancestors.
            let ancestor = range.commonAncestorContainer;
            if (ancestor.nodeType === Node.TEXT_NODE) ancestor = ancestor.parentNode;
            for (; ancestor !== source; ancestor = ancestor.parentNode) {
                const wrap = ancestor.cloneNode(false);
                wrap.append(content);
                content = wrap;
            }
            const piece = block.cloneNode(false);
            if (code) {
                const label = block.querySelector(":scope > .astr-code-language");
                if (label) piece.append(label.cloneNode(true));
                const inner = code.cloneNode(false);
                inner.append(content);
                piece.append(inner);
            } else {
                piece.append(content);
            }
            return piece;
        }};
    }

    function parts(block) {
        if (block.matches("pre, p, blockquote") && !block.querySelector("table, pre, ol, ul")) {
            return textParts(block);
        }
        if (block.matches("ol, ul")) {
            const items = Array.from(block.children);
            return {count: items.length, fragment(start, stop) {
                const piece = block.cloneNode(false);
                if (block.matches("ol")) piece.start = block.start + start;
                for (const item of items.slice(start, stop)) piece.append(item.cloneNode(true));
                return piece;
            }};
        }
        if (block.matches("table") && block.tBodies.length === 1 &&
            !block.querySelector("tfoot, td[rowspan], th[rowspan]")) {
            const body = block.tBodies[0];
            const rows = Array.from(body.rows);
            return {count: rows.length, fragment(start, stop) {
                const piece = block.cloneNode(false);
                for (const child of block.children) {
                    if (child !== body) piece.append(child.cloneNode(true));
                }
                const group = body.cloneNode(false);
                for (const row of rows.slice(start, stop)) group.append(row.cloneNode(true));
                piece.append(group);
                return piece;
            }};
        }
        return null;
    }

    // Measure fragments in the original card so wrapping, row heights, repeated
    // table headers and code labels are included in the actual height budget.
    function split(block, limit) {
        const source = parts(block);
        if (!source || !source.count) return false;
        const pieces = [];
        let start = 0;
        const target = Math.ceil(rect(block).height / limit);
        while (start < source.count) {
            if (pieces.length >= maxPages) return false;
            const remaining = Math.max(1, target - pieces.length);
            let lo = start, hi = start + Math.ceil((source.count - start) / remaining);
            while (lo < hi) {
                const mid = Math.ceil((lo + hi) / 2);
                const probe = source.fragment(start, mid);
                block.before(probe);
                const fits = rect(probe).height <= limit;
                probe.remove();
                if (fits) lo = mid;
                else hi = mid - 1;
            }
            if (lo === start) return false;
            // Prefer a nearby punctuation mark over splitting a word.
            if (source.breaks && lo < source.count) {
                const floor = lo - Math.min(24, Math.floor((lo - start) / 8));
                for (let i = lo; i > floor; i--) {
                    if (source.breaks.has(i)) {
                        lo = i;
                        break;
                    }
                }
            }
            const piece = source.fragment(start, lo);
            if (start) piece.dataset.astrContinued = "1";
            pieces.push(piece);
            start = lo;
        }
        // Ignore repeated headers and language labels, but never lose a row,
        // an inline formula or even a newline from a code block.
        const payload = el => el.matches("table") ? el.tBodies[0].textContent :
            (el.querySelector(":scope > code") && el.matches("pre") ?
                el.querySelector(":scope > code").textContent : el.textContent);
        const normalize = text => block.matches("pre") ? text : text.replace(/\s/g, "");
        if (normalize(pieces.map(payload).join("")) !== normalize(payload(block))) return false;
        block.replaceWith(...pieces);
        return true;
    }

    if (!assignments) {
        // Plain text and adjacent inline nodes (including <br>) are not
        // individually pageable. Keep them together in one paragraph.
        let paragraph;
        for (const node of Array.from(root.childNodes)) {
            if (node.nodeType === Node.TEXT_NODE && !node.data.trim() && !paragraph) continue;
            if (node.nodeType === Node.TEXT_NODE ||
                (node.nodeType === Node.ELEMENT_NODE && getComputedStyle(node).display.startsWith("inline"))) {
                if (!paragraph) {
                    paragraph = document.createElement("p");
                    node.before(paragraph);
                }
                paragraph.append(node);
            } else {
                paragraph = null;
            }
        }
        const style = getComputedStyle(card);
        if (style.position === "static") card.style.position = "relative";
        card.style.boxSizing = "border-box";
        if (showNumbers && parseFloat(style.paddingBottom) < 32) card.style.paddingBottom = "32px";
        const overhead = Math.ceil(rect(card).height - rect(root).height);
        const budget = height - overhead;
        if (budget <= 1) return {error: "页边距超过可用页高"};
        for (const el of Array.from(root.children)) {
            if (rect(el).height > budget - 1 && !split(el, budget - 1)) {
                const label = {pre:"代码", table:"表格", ol:"列表", ul:"列表", p:"段落"};
                return {error: (label[el.localName] || "内容块") + "超过分页上限，无法完整分段，请拆分内容或调大页高"};
            }
        }
        return {budget};
    }

    const children = Array.from(root.children);
    const before = root.textContent.replace(/\s/g, "");
    const count = root.querySelectorAll('mjx-container[jax="SVG"]').length;
    root.replaceChildren();
    const empty = card.cloneNode(true);
    const pages = assignments.map((indexes, index) => {
        const sheet = index ? empty.cloneNode(true) : card;
        if (index) card.parentNode.append(sheet);
        sheet.dataset.astrRenderPage = String(index + 1);
        Object.assign(sheet.style, {height: height + "px", overflow: "hidden", boxShadow: "none"});
        const main = sheet.querySelector(".content");
        for (const i of indexes) main.append(children[i]);
        return {sheet, main};
    });
    const text = pages.map(p => p.main.textContent).join("").replace(/\s/g, "");
    const total = pages.reduce((n,p) => n+p.main.querySelectorAll('mjx-container[jax="SVG"]').length, 0);
    if (text !== before || total !== count) return {error: "分页内容校验失败，未输出不完整图片"};

    // Check the final geometry, not just the measurements from the long page.
    let extra = 0;
    for (const {sheet, main} of pages) {
        const bottom = rect(sheet).bottom - parseFloat(getComputedStyle(sheet).borderBottomWidth);
        const end = Math.max(rect(main).bottom, ...Array.from(main.children, el => rect(el).bottom));
        const needsFooter = showNumbers || main.firstElementChild?.hasAttribute("data-astr-continued");
        extra = Math.max(extra, Math.ceil(end + (needsFooter ? 32 : 8) - bottom),
                         sheet.scrollHeight - sheet.clientHeight);
    }
    if (height + extra > maxHeight) {
        return {error: "实际排版超过页高上限，请调大页高或减小字号"};
    }
    const finalHeight = height + extra;
    for (const [i, {sheet, main}] of pages.entries()) {
        sheet.style.height = finalHeight + "px";
        const continued = main.firstElementChild?.hasAttribute("data-astr-continued");
        if ((!showNumbers && !continued) || pages.length < 2) continue;
        const footer = document.createElement("div");
        footer.dataset.astrFolio = "";
        const shade = getComputedStyle(main).color;
        footer.style.cssText = "position:absolute;bottom:6px;left:0;right:0;display:flex;" +
            "justify-content:center;align-items:center;gap:10px;height:26px;" +
            "font:20px/1 Arial,sans-serif;font-variant-numeric:tabular-nums;color:var(--astr-folio-color," + shade + ")";
        function item(text, style) {
            const span = document.createElement("span");
            span.textContent = text;
            span.style.cssText = style;
            footer.append(span);
        }
        const line = "height:1px;width:36px;background:currentColor;opacity:.45";
        item("", line);
        if (continued) item("续", "font:14px/1 system-ui,sans-serif");
        if (showNumbers) {
            item(String(i + 1), "font-weight:700");
            item("/", "font:17px/1 Georgia,serif;opacity:.7");
            item(String(pages.length), "opacity:.85");
        }
        item("", line);
        sheet.append(footer);
    }
    for (const {sheet, main} of pages) {
        const footer = sheet.querySelector("[data-astr-folio]");
        if (Math.abs(rect(sheet).height - finalHeight) > 1 ||
            sheet.scrollHeight > sheet.clientHeight + 1 ||
            (footer && rect(footer).top < rect(main).bottom - 1)) {
            return {error: "分页后正文超出卡片，请增大页高或检查模板样式"};
        }
    }
    return {height: finalHeight};
}
