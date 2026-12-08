// State
let currentQuery = "";
let currentCategory = "all";
let currentView = "search";
let viewMode = "grid";
let cnyGbpRate = 0.11;
let sessionStatus = "guest";
let currentOffset = 0;
let lastSearchTotal = 0;
let isLoadingMore = false;
let hasMore = false;
const SCROLL_PAGE_SIZE = 12;

// Seller storefront state
let sellerMode = false;
let sellerSellerId = "";
let sellerOffset = 0;
let sellerHasMore = false;
let sellerLoading = false;

const itemStore = new Map();
const renderedItemIds = new Set();

// Elements
const searchInput = document.getElementById("searchInput");
const results = document.getElementById("results");
const statusBar = document.getElementById("statusBar");
const translateBadge = document.getElementById("translateBadge");

// Search on Enter
searchInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
        currentQuery = searchInput.value.trim();
        if (currentQuery) {
            showView("search");
            if (currentQuery.includes("goofish.com")) {
                doUrlLookup(currentQuery);
            } else {
                doSearch();
            }
        }
    }
});

// Category tabs
document.getElementById("categoryTabs")?.addEventListener("click", (e) => {
    const tab = e.target.closest(".cat-tab");
    if (!tab) return;
    document.querySelectorAll(".cat-tab").forEach(t => t.classList.remove("active"));
    tab.classList.add("active");
    currentCategory = tab.dataset.cat;
    if (currentQuery) doSearch();
});

// Delegated click handlers for cards and heart buttons
document.addEventListener("click", (e) => {
    const heartBtn = e.target.closest(".heart-btn");
    if (heartBtn) {
        e.stopPropagation();
        const itemId = heartBtn.dataset.itemId;
        if (itemId && itemStore.has(itemId)) {
            toggleSave(heartBtn, itemStore.get(itemId));
        }
        return;
    }
    const card = e.target.closest(".product-card");
    if (card) {
        const itemId = card.dataset.itemId;
        if (itemId && itemStore.has(itemId)) {
            openDrawer(itemStore.get(itemId));
        }
    }
});

// Init
checkSession();
loadSavedCount();

// ── Search ──

async function doSearch(append = false) {
    if (!currentQuery) return;
    if (isLoadingMore && append) return;

    if (!append) {
        currentOffset = 0;
        renderedItemIds.clear();
        results.innerHTML = Array(8).fill('<div class="skeleton rounded-xl h-72"></div>').join("");
        showStatusBar("Searching silently in background...", "#EFF6FF", "#1D4ED8");
        hideScrollEnd();
    } else {
        showScrollSkeletons();
    }
    isLoadingMore = append;

    const params = new URLSearchParams({
        q: currentQuery,
        offset: currentOffset,
        limit: SCROLL_PAGE_SIZE,
        include_sold: document.getElementById("filterSold")?.checked ?? false,
        sort: document.getElementById("sortSelect")?.value ?? "relevance",
        category: currentCategory,
        filter_spam: document.getElementById("settingsSpamFilter")?.checked ?? true,
    });
    const minP = document.getElementById("filterMin")?.value;
    const maxP = document.getElementById("filterMax")?.value;
    if (minP) params.set("min_price", minP);
    if (maxP) params.set("max_price", maxP);
    if (document.getElementById("filterPersonal")?.checked) params.set("personal_only", "true");
    if (document.getElementById("filterFreeShip")?.checked) params.set("free_shipping", "true");
    if (document.getElementById("filterBrandNew")?.checked) params.set("brand_new", "true");
    if (document.getElementById("filterNoCache")?.checked && !append) params.set("no_cache", "true");

    try {
        const res = await fetch(`/api/search?${params}`);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${res.status}`);
        }
        const data = await res.json();
        sessionStatus = data.session || sessionStatus;
        if (data.rate) cnyGbpRate = data.rate;
        updateSessionUI();

        if (data.query_translated) {
            if (translateBadge) {
                translateBadge.textContent = `"${currentQuery}" → "${data.query_translated}"`;
                translateBadge.classList.remove("hidden");
            }
        } else {
            if (translateBadge) translateBadge.classList.add("hidden");
        }

        if (!append) results.innerHTML = "";
        removeScrollSkeletons();

        if (data.items.length === 0 && !append) {
            showStatusBar("No listings found. Try different keywords.", "#FEF3C7", "#92400E");
            return;
        }

        const showGBP = document.getElementById("showGBP")?.checked ?? false;
        let added = 0;
        data.items.forEach(item => {
            const iid = String(item.id);
            if (renderedItemIds.has(iid)) return;
            renderedItemIds.add(iid);
            itemStore.set(iid, item);
            results.appendChild(createCard(item, showGBP));
            added++;
        });

        lastSearchTotal = data.total || 0;
        hasMore = data.has_more ?? false;
        currentOffset += data.items.length;

        const srcMap = { goofish_live: "Live Goofish", apify: "Apify", rapidapi: "RapidAPI", bing_search: "Web Index" };
        const srcLabel = srcMap[data.items[0]?.source] || "Web Index";
        showStatusBar(`${renderedItemIds.size} of ${lastSearchTotal} listings via ${srcLabel}`, "#ECFDF5", "#065F46");
        if (data.apify) updateApifyUI(data.apify);
        if (data.rapidapi) updateRapidApiUI(data.rapidapi);

        if (!hasMore) showScrollEnd();
    } catch (err) {
        console.error("doSearch error:", err);
        removeScrollSkeletons();
        if (!append) results.innerHTML = "";
        showStatusBar(`Error: ${err.message}`, "#FEF2F2", "#991B1B");
    } finally {
        isLoadingMore = false;
    }
}

function renderCards(items) {
    const showGBP = document.getElementById("showGBP")?.checked ?? false;
    items.forEach(item => {
        const iid = String(item.id);
        if (renderedItemIds.has(iid)) return;
        renderedItemIds.add(iid);
        itemStore.set(iid, item);
        results.appendChild(createCard(item, showGBP));
    });
}

// ── URL Lookup ──

async function doUrlLookup(url) {
    showStatusBar("Looking up Goofish URL...", "#FFF7ED", "#9A3412");
    results.innerHTML = "";
    try {
        const res = await fetch(`/api/lookup/url?url=${encodeURIComponent(url)}`);
        if (!res.ok) {
            showStatusBar("URL lookup failed — not a valid Goofish link", "#FEF2F2", "#991B1B");
            return;
        }
        const data = await res.json();
        if (data.type === "seller") {
            openSellerStorefront(data.seller_id, data.profile, data.items, data.has_more, data.total);
        } else if (data.items && data.items.length > 0) {
            renderCards(data.items);
            showStatusBar(`Found ${data.items.length} item(s) from URL`, "#ECFDF5", "#065F46");
        } else {
            showStatusBar("No results found for this URL", "#FEF2F2", "#991B1B");
        }
    } catch {
        showStatusBar("URL lookup error", "#FEF2F2", "#991B1B");
    }
}

async function loadSellerStore(sellerId, append = false) {
    if (!append) {
        sellerMode = true;
        sellerSellerId = sellerId;
        sellerOffset = 0;
        sellerHasMore = false;
        sellerLoading = true;
        renderedItemIds.clear();
        results.innerHTML = "";
        showView("search");
        showStatusBar(`Loading seller's storefront...`, "#FFF7ED", "#9A3412");
    } else {
        sellerLoading = true;
        showScrollSkeletons();
    }

    try {
        const res = await fetch(`/api/seller/${encodeURIComponent(sellerId)}?offset=${sellerOffset}&limit=${SCROLL_PAGE_SIZE}`);
        if (!res.ok) {
            showStatusBar("Could not load seller's store", "#FEF2F2", "#991B1B");
            sellerLoading = false;
            return;
        }
        const data = await res.json();
        sellerHasMore = !!data.has_more;

        if (!append) {
            openSellerStorefront(sellerId, data.profile, data.items, data.has_more, data.total);
        } else {
            removeScrollSkeletons();
            appendSellerItems(data.items);
            if (!sellerHasMore) showScrollEnd();
        }
        sellerOffset += data.items?.length || 0;
    } catch (err) {
        console.error(err);
        showStatusBar("Seller store error", "#FEF2F2", "#991B1B");
    }
    sellerLoading = false;
}

function openSellerStorefront(sellerId, profile, items, hasMoreItems, total) {
    sellerMode = true;
    sellerSellerId = sellerId;
    sellerHasMore = !!hasMoreItems;
    sellerOffset = items?.length || 0;
    renderedItemIds.clear();
    results.innerHTML = "";
    hideScrollEnd();

    // Profile header
    const header = document.createElement("div");
    header.id = "sellerProfileHeader";
    header.className = "bg-white rounded-xl p-5 mb-5 flex items-center gap-4 shadow-sm border border-gray-100";

    const avatar = document.createElement("div");
    avatar.className = "flex-shrink-0";
    const avatarImg = document.createElement("img");
    const avatarUrl = profile?.avatar || "";
    if (avatarUrl) {
        avatarImg.src = avatarUrl;
    } else {
        avatarImg.src = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='56' height='56'%3E%3Crect width='56' height='56' fill='%23e5e7eb' rx='28'/%3E%3Ctext x='28' y='34' text-anchor='middle' fill='%239ca3af' font-size='22'%3E%3F%3C/text%3E%3C/svg%3E";
    }
    avatarImg.alt = profile?.name || "Seller";
    avatarImg.className = "w-14 h-14 rounded-full object-cover border-2 border-indigo-100";
    avatarImg.onerror = function() { this.src = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='56' height='56'%3E%3Crect width='56' height='56' fill='%23e5e7eb' rx='28'/%3E%3Ctext x='28' y='34' text-anchor='middle' fill='%239ca3af' font-size='22'%3E%3F%3C/text%3E%3C/svg%3E"; };
    avatar.appendChild(avatarImg);
    header.appendChild(avatar);

    const info = document.createElement("div");
    info.className = "flex-1 min-w-0";

    const nameRow = document.createElement("div");
    nameRow.className = "flex items-center gap-2 mb-1";
    const nameEl = document.createElement("h2");
    nameEl.className = "text-lg font-bold text-gray-900 truncate";
    nameEl.textContent = profile?.name || `Seller ${sellerId}`;
    nameRow.appendChild(nameEl);
    if (profile?.credit) {
        const creditBadge = document.createElement("span");
        creditBadge.className = "px-2 py-0.5 bg-yellow-50 text-yellow-700 text-xs font-medium rounded-full";
        creditBadge.textContent = `Credit: ${profile.credit}`;
        nameRow.appendChild(creditBadge);
    }
    info.appendChild(nameRow);

    if (profile?.bio) {
        const bio = document.createElement("p");
        bio.className = "text-sm text-gray-500 truncate mb-1";
        bio.textContent = profile.bio;
        info.appendChild(bio);
    }

    const statsRow = document.createElement("div");
    statsRow.className = "flex items-center gap-3 text-xs text-gray-400";
    if (profile?.location) {
        const loc = document.createElement("span");
        loc.textContent = `📍 ${profile.location}`;
        statsRow.appendChild(loc);
    }
    const countSpan = document.createElement("span");
    countSpan.textContent = `${total || 0} listings`;
    statsRow.appendChild(countSpan);
    info.appendChild(statsRow);
    header.appendChild(info);

    // Back button
    const backBtn = document.createElement("button");
    backBtn.className = "flex-shrink-0 px-3 py-1.5 bg-gray-100 hover:bg-gray-200 text-gray-600 text-sm rounded-lg transition-colors";
    backBtn.textContent = "← Back";
    backBtn.addEventListener("click", () => {
        sellerMode = false;
        sellerSellerId = "";
        const existing = document.getElementById("sellerProfileHeader");
        if (existing) existing.remove();
        results.innerHTML = "";
        hideScrollEnd();
        showStatusBar("", "", "");
    });
    header.appendChild(backBtn);

    results.parentElement.insertBefore(header, results);

    if (!items || items.length === 0) {
        showStatusBar("Seller has no active listings", "#FEF2F2", "#991B1B");
        return;
    }
    appendSellerItems(items);
    showStatusBar(`Seller's store: ${total || items.length} items`, "#EEF2FF", "#3730A3");
}

function appendSellerItems(items) {
    if (!items) return;
    const showGBP = document.getElementById("showGBP")?.checked;
    for (const item of items) {
        if (renderedItemIds.has(String(item.id))) continue;
        renderedItemIds.add(String(item.id));
        itemStore.set(String(item.id), item);
        results.appendChild(createCard(item, showGBP));
    }
}

// ── Card (safe DOM creation) ──

function createCard(item, showGBP) {
    const card = document.createElement("div");
    card.className = "product-card bg-white rounded-xl overflow-hidden cursor-pointer";
    card.dataset.itemId = String(item.id);

    const hasImage = item.images && item.images.length > 0 && item.images[0];
    const priceCNY = item.price != null ? `¥${formatNum(item.price)}` : "";
    const priceGBP = showGBP && item.price != null ? `~£${formatNum(item.price * cnyGbpRate)}` : "";
    const isSaved = item.saved ? "saved" : "";
    const srcClass = item.source === "goofish_live" ? "source-live" : item.source === "apify" ? "source-apify" : item.source === "rapidapi" ? "source-rapidapi" : "source-index";
    const srcText = item.source === "goofish_live" ? "Live" : item.source === "apify" ? "Apify" : item.source === "rapidapi" ? "API" : "Index";

    // Image container
    const imgWrap = document.createElement("div");
    imgWrap.className = "relative";
    imgWrap.style.aspectRatio = "4/5";

    if (hasImage) {
        const img = document.createElement("img");
        img.src = item.images[0];
        img.alt = "";
        img.className = "w-full h-full object-cover bg-gray-100";
        img.loading = "lazy";
        img.addEventListener("error", () => {
            const fallback = document.createElement("div");
            fallback.className = "w-full h-full bg-gradient-to-br from-gray-50 to-gray-100 flex items-center justify-center p-4";
            const p = document.createElement("p");
            p.className = "text-xs text-gray-400 text-center line-clamp-2";
            p.textContent = item.title || "";
            fallback.appendChild(p);
            imgWrap.replaceChildren(fallback);
            imgWrap.appendChild(heartBtn);
            if (dealBadge) imgWrap.appendChild(dealBadge);
        });
        imgWrap.appendChild(img);
    } else {
        const fallback = document.createElement("div");
        fallback.className = "w-full h-full bg-gradient-to-br from-gray-50 to-gray-100 flex items-center justify-center p-6";
        const p = document.createElement("p");
        p.className = "text-sm text-gray-400 text-center line-clamp-2";
        p.textContent = item.description || item.title || "No preview";
        fallback.appendChild(p);
        imgWrap.appendChild(fallback);
    }

    // Heart button
    const heartBtn = document.createElement("button");
    heartBtn.className = `heart-btn ${isSaved} absolute top-2.5 right-2.5 w-9 h-9 rounded-full bg-white shadow-sm flex items-center justify-center hover:scale-110 transition-transform`;
    heartBtn.dataset.itemId = String(item.id);
    heartBtn.innerHTML = `<svg class="w-5 h-5" fill="${item.saved ? 'currentColor' : 'none'}" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4.318 6.318a4.5 4.5 0 000 6.364L12 20.364l7.682-7.682a4.5 4.5 0 00-6.364-6.364L12 7.636l-1.318-1.318a4.5 4.5 0 00-6.364 0z"/></svg>`;
    imgWrap.appendChild(heartBtn);

    // Deal badge
    let dealBadge = null;
    if (item.deal_score && item.deal_score >= 20) {
        dealBadge = document.createElement("span");
        dealBadge.className = "deal-badge absolute top-2.5 left-2.5";
        dealBadge.textContent = `${item.deal_score}% off`;
        imgWrap.appendChild(dealBadge);
    }

    card.appendChild(imgWrap);

    // Info section
    const info = document.createElement("div");
    info.className = "p-3";

    const title = document.createElement("h3");
    title.className = "text-sm font-medium text-gray-800 line-clamp-2 mb-1.5";
    title.textContent = item.title || "";
    info.appendChild(title);

    const priceRow = document.createElement("div");
    priceRow.className = "flex items-baseline gap-2 mb-1";
    if (priceCNY) {
        const cnySpan = document.createElement("span");
        cnySpan.className = "text-base font-bold text-gray-900";
        cnySpan.textContent = priceCNY;
        priceRow.appendChild(cnySpan);
    } else {
        const na = document.createElement("span");
        na.className = "text-sm text-gray-400";
        na.textContent = "Price N/A";
        priceRow.appendChild(na);
    }
    if (priceGBP) {
        const gbpSpan = document.createElement("span");
        gbpSpan.className = "text-xs text-gray-400";
        gbpSpan.textContent = priceGBP;
        priceRow.appendChild(gbpSpan);
    }
    info.appendChild(priceRow);

    // Seller row
    if (item.seller) {
        const sellerRow = document.createElement("div");
        sellerRow.className = "flex items-center gap-1.5 mb-1";
        const sellerName = document.createElement("span");
        sellerName.className = "seller-badge truncate";
        sellerName.textContent = `@${item.seller}`;
        if (item.seller_id) {
            sellerName.style.cursor = "pointer";
            sellerName.title = "View seller's store";
            sellerName.addEventListener("click", (e) => {
                e.stopPropagation();
                loadSellerStore(item.seller_id);
            });
        }
        sellerRow.appendChild(sellerName);
        if (item.condition) {
            const condBadge = document.createElement("span");
            condBadge.className = "personal-badge";
            condBadge.textContent = item.condition;
            sellerRow.appendChild(condBadge);
        }
        info.appendChild(sellerRow);
    }

    // Description preview
    const desc = item.description || "";
    if (desc) {
        const descP = document.createElement("p");
        descP.className = "desc-preview line-clamp-2 mb-1";
        descP.textContent = desc;
        info.appendChild(descP);
    }

    const meta = document.createElement("div");
    meta.className = "flex items-center justify-between text-xs text-gray-400";
    const loc = document.createElement("span");
    loc.textContent = item.location || "";
    meta.appendChild(loc);
    const srcSpan = document.createElement("span");
    srcSpan.className = `px-1.5 py-0.5 rounded text-xs font-medium ${srcClass}`;
    srcSpan.textContent = srcText;
    meta.appendChild(srcSpan);
    info.appendChild(meta);

    card.appendChild(info);
    return card;
}

// ── Drawer ──

function openDrawer(item) {
    const container = document.getElementById("drawerContent");
    if (!container) return;
    container.innerHTML = "";

    const showGBP = document.getElementById("showGBP")?.checked ?? false;
    const priceCNY = item.price != null ? `¥${formatNum(item.price)}` : "Price N/A";
    const priceGBP = showGBP && item.price != null ? ` · ~£${formatNum(item.price * cnyGbpRate)}` : "";
    const hasImage = item.images && item.images.length > 0 && item.images[0];

    // Gallery container for all photos
    const gallery = document.createElement("div");
    gallery.id = "drawerGallery";
    gallery.className = "mb-4";
    if (hasImage) {
        const img = document.createElement("img");
        img.src = item.images[0];
        img.className = "w-full rounded-xl bg-gray-100";
        img.loading = "lazy";
        gallery.appendChild(img);
    }
    container.appendChild(gallery);

    const h2 = document.createElement("h2");
    h2.id = "drawerTitle";
    h2.className = "text-lg font-bold text-gray-900 mb-1";
    h2.textContent = item.title || "";
    container.appendChild(h2);

    const titleEn = document.createElement("div");
    titleEn.id = "drawerTitleEn";
    titleEn.className = "text-sm text-blue-600 italic mb-2 hidden";
    container.appendChild(titleEn);

    const price = document.createElement("div");
    price.className = "text-2xl font-bold text-gray-900 mb-3";
    price.textContent = priceCNY + priceGBP;
    container.appendChild(price);

    if (item.deal_score && item.deal_score >= 20) {
        const badge = document.createElement("span");
        badge.className = "deal-badge mb-3 inline-block";
        badge.textContent = `${item.deal_score}% below median`;
        container.appendChild(badge);
    }

    // Clickable Seller Bar
    const sellerBar = document.createElement("div");
    sellerBar.className = "flex items-center gap-3 p-3 mb-4 bg-gray-50 rounded-xl cursor-pointer hover:bg-gray-100 transition-colors";
    const avatarImg = document.createElement("div");
    avatarImg.className = "w-10 h-10 rounded-full bg-gray-300 flex items-center justify-center text-gray-500 text-lg overflow-hidden flex-shrink-0";
    if (item.seller_avatar) {
        const avImg = document.createElement("img");
        avImg.src = item.seller_avatar;
        avImg.className = "w-full h-full object-cover";
        avatarImg.innerHTML = "";
        avatarImg.appendChild(avImg);
    } else {
        avatarImg.textContent = "👤";
    }
    sellerBar.appendChild(avatarImg);
    const sellerInfo = document.createElement("div");
    sellerInfo.className = "flex-1 min-w-0";
    const sellerName = document.createElement("div");
    sellerName.className = "font-semibold text-gray-900 truncate";
    sellerName.textContent = item.seller ? `@${item.seller}` : (item.seller_id ? `Seller #${item.seller_id}` : "Unknown Seller");
    sellerInfo.appendChild(sellerName);
    const sellerCta = document.createElement("div");
    sellerCta.className = "text-xs text-blue-600 font-medium";
    sellerCta.textContent = "View Seller's Store →";
    sellerInfo.appendChild(sellerCta);
    sellerBar.appendChild(sellerInfo);
    sellerBar.addEventListener("click", async () => {
        let sid = item.seller_id;
        if (!sid) {
            try {
                const res = await fetch(`/api/item/${item.id}/detail`);
                if (res.ok) {
                    const d = await res.json();
                    sid = d.seller_id || "";
                }
            } catch (e) { console.error(e); }
        }
        if (sid) {
            closeDrawer();
            loadSellerStore(sid, false);
        }
    });
    container.appendChild(sellerBar);

    const details = document.createElement("div");
    details.className = "space-y-2 text-sm text-gray-600 mb-4";
    if (item.location) {
        const d = document.createElement("div");
        d.innerHTML = '<span class="font-medium">Location:</span> ';
        d.appendChild(document.createTextNode(item.location));
        details.appendChild(d);
    }
    if (item.condition) {
        const d = document.createElement("div");
        d.innerHTML = '<span class="font-medium">Condition:</span> ';
        d.appendChild(document.createTextNode(item.condition));
        details.appendChild(d);
    }
    if (item.source) {
        const d = document.createElement("div");
        d.innerHTML = '<span class="font-medium">Source:</span> ';
        const srcNames = { goofish_live: "Live Goofish", apify: "Apify Goofish", bing_search: "Bing Web Index" };
        d.appendChild(document.createTextNode(srcNames[item.source] || "Bing Web Index"));
        details.appendChild(d);
    }
    if (item.specs && typeof item.specs === "object") {
        for (const [k, v] of Object.entries(item.specs)) {
            const d = document.createElement("div");
            const label = document.createElement("span");
            label.className = "font-medium";
            label.textContent = k.replace(/_/g, " ") + ": ";
            d.appendChild(label);
            d.appendChild(document.createTextNode(String(v)));
            details.appendChild(d);
        }
    }
    container.appendChild(details);

    // Description area (will be hydrated)
    const descBox = document.createElement("div");
    descBox.id = "drawerDesc";
    descBox.className = "text-sm text-gray-500 mb-4 p-3 bg-gray-50 rounded-lg whitespace-pre-line";
    descBox.textContent = item.description || "Loading full description...";
    container.appendChild(descBox);

    const descEn = document.createElement("div");
    descEn.id = "drawerDescEn";
    descEn.className = "text-sm text-blue-600 italic mb-4 p-3 bg-blue-50 rounded-lg whitespace-pre-line hidden";
    container.appendChild(descEn);

    const link = document.createElement("a");
    link.href = item.url || "#";
    link.target = "_blank";
    link.rel = "noopener";
    link.className = "block w-full text-center py-3 rounded-xl font-semibold text-white";
    link.style.background = "var(--primary)";
    link.textContent = "Open on Goofish ↗";
    container.appendChild(link);

    document.getElementById("drawer")?.classList.add("open");
    document.getElementById("drawerOverlay")?.classList.add("open");

    // Hydrate full detail asynchronously
    hydrateDrawerDetail(item.id);
}

async function hydrateDrawerDetail(itemId) {
    try {
        const res = await fetch(`/api/item/${itemId}/detail`);
        if (!res.ok) return;
        const d = await res.json();

        const gallery = document.getElementById("drawerGallery");
        if (gallery && d.images && d.images.length > 1) {
            gallery.innerHTML = "";
            const scroll = document.createElement("div");
            scroll.className = "flex gap-2 overflow-x-auto pb-2 snap-x snap-mandatory";
            for (const src of d.images) {
                if (!src) continue;
                const img = document.createElement("img");
                img.src = src.startsWith("//") ? "https:" + src : src;
                img.className = "w-full flex-shrink-0 rounded-xl bg-gray-100 snap-center";
                img.loading = "lazy";
                scroll.appendChild(img);
            }
            gallery.appendChild(scroll);
        }

        const descBox = document.getElementById("drawerDesc");
        if (descBox && d.description) {
            descBox.textContent = d.description;
        }

        const titleEn = document.getElementById("drawerTitleEn");
        if (titleEn && d.title_en) {
            titleEn.textContent = d.title_en;
            titleEn.classList.remove("hidden");
        }

        const descEn = document.getElementById("drawerDescEn");
        if (descEn && d.description_en) {
            descEn.textContent = "🇬🇧 " + d.description_en;
            descEn.classList.remove("hidden");
        }

        if (d.seller_id) {
            const stored = itemStore.get(itemId);
            if (stored) stored.seller_id = d.seller_id;
        }
    } catch (e) {
        console.error("Detail hydration error:", e);
    }
}

function closeDrawer() {
    document.getElementById("drawer")?.classList.remove("open");
    document.getElementById("drawerOverlay")?.classList.remove("open");
}

// ── Saved Deals ──

async function toggleSave(btn, item) {
    const isSaved = btn.classList.contains("saved");
    if (isSaved) {
        await fetch(`/api/deals/${item.id}`, { method: "DELETE", headers: { "X-Requested-With": "XMLHttpRequest" } });
        btn.classList.remove("saved");
        btn.querySelector("svg").setAttribute("fill", "none");
    } else {
        await fetch("/api/deals/save", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
            body: JSON.stringify({ item }),
        });
        btn.classList.add("saved");
        btn.querySelector("svg").setAttribute("fill", "currentColor");
    }
    loadSavedCount();
}

async function loadSavedCount() {
    try {
        const res = await fetch("/api/deals");
        const data = await res.json();
        const badge = document.getElementById("savedBadge");
        if (data.total > 0) {
            if (badge) { badge.textContent = data.total; badge.classList.remove("hidden"); }
        } else {
            if (badge) badge.classList.add("hidden");
        }
    } catch {}
}

async function loadSavedDeals() {
    const container = document.getElementById("savedResults");
    const empty = document.getElementById("savedEmpty");
    if (!container) return;
    try {
        const res = await fetch("/api/deals");
        const data = await res.json();
        container.innerHTML = "";
        if (data.items.length === 0) {
            if (empty) empty.classList.remove("hidden");
        } else {
            if (empty) empty.classList.add("hidden");
            const showGBP = document.getElementById("showGBP")?.checked ?? false;
            data.items.forEach(item => {
                item.saved = true;
                itemStore.set(String(item.id), item);
                container.appendChild(createCard(item, showGBP));
            });
        }
    } catch {}
}

// ── Session ──

async function checkSession() {
    try {
        const res = await fetch("/api/session/status");
        const data = await res.json();
        sessionStatus = data.status;
        updateSessionUI();
    } catch {}
}

function updateSessionUI() {
    const labels = { guest: "Guest Mode", connected: "Full Access", expired: "Session Expired" };
    const headerStatus = document.getElementById("headerStatus");
    if (headerStatus) headerStatus.textContent = labels[sessionStatus] || "Guest Mode";
    const headerDot = document.getElementById("headerDot");
    if (headerDot) headerDot.className = `status-dot ${sessionStatus}`;
    const sidebarDot = document.getElementById("sidebarDot");
    if (sidebarDot) sidebarDot.className = `status-dot ${sessionStatus}`;

    const connectedDiv = document.getElementById("accountConnected");
    const actionsDiv = document.getElementById("accountActions");
    if (sessionStatus === "connected") {
        actionsDiv?.classList.add("hidden");
        connectedDiv?.classList.remove("hidden");
    } else {
        actionsDiv?.classList.remove("hidden");
        connectedDiv?.classList.add("hidden");
    }

    const lockBanner = document.getElementById("liveLockBanner");
    const liveConnected = document.getElementById("liveConnected");
    if (sessionStatus === "connected") {
        lockBanner?.classList.add("hidden");
        liveConnected?.classList.remove("hidden");
    } else {
        lockBanner?.classList.remove("hidden");
        liveConnected?.classList.add("hidden");
    }
}

async function startLogin() {
    const btn = document.getElementById("connectBtn");
    if (!btn) return;
    btn.disabled = true;
    btn.innerHTML = '<svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path></svg> Opening login window...';

    try {
        const res = await fetch("/api/session/login", { method: "POST", headers: { "X-Requested-With": "XMLHttpRequest" } });
        const data = await res.json();
        if (data.success) {
            sessionStatus = "connected";
            updateSessionUI();
        } else {
            alert(data.error || "Login failed");
        }
    } catch (e) {
        alert("Login error: " + e.message);
    }
    btn.disabled = false;
    btn.innerHTML = '<svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v1m6 11h2m-6 0h-2v4m0-11v3m0 0h.01M12 12h4.01M16 20h4M4 12h4m12 0h.01M5 8h2a1 1 0 001-1V5a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1zm12 0h2a1 1 0 001-1V5a1 1 0 00-1-1h-2a1 1 0 00-1 1v2a1 1 0 001 1zM5 20h2a1 1 0 001-1v-2a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1z"/></svg> Connect via Alipay QR';
}

async function doLogout() {
    await fetch("/api/session/logout", { method: "POST", headers: { "X-Requested-With": "XMLHttpRequest" } });
    sessionStatus = "guest";
    updateSessionUI();
}

// ── Views ──

function showView(view) {
    currentView = view;
    ["search", "live", "saved", "settings", "account"].forEach(v => {
        document.getElementById(`view-${v}`)?.classList.toggle("hidden", v !== view);
    });
    document.querySelectorAll(".sidebar-link").forEach(l => {
        l.classList.toggle("active", l.dataset.view === view);
    });
    if (view === "saved") loadSavedDeals();
}

function setView(mode) {
    viewMode = mode;
    document.getElementById("gridBtn")?.classList.toggle("active", mode === "grid");
    document.getElementById("listBtn")?.classList.toggle("active", mode === "list");
    if (mode === "list") {
        results.className = "space-y-3";
    } else {
        results.className = "grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4";
    }
}

// ── Helpers ──

function showStatusBar(msg, bg, color) {
    statusBar.style.background = bg;
    statusBar.style.color = color;
    statusBar.textContent = msg;
    statusBar.classList.remove("hidden");
}

function formatNum(n) {
    return n.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDrawer();
});

// GBP toggle re-renders
document.getElementById("showGBP")?.addEventListener("change", () => {
    if (currentQuery && results.children.length > 0) doSearch();
});

// ── Apify Settings ──

function updateApifyUI(status) {
    const badge = document.getElementById("apifyBadge");
    const calls = document.getElementById("apifyCallsToday");
    if (!badge) return;
    if (status.active) {
        badge.textContent = "Active";
        badge.className = "text-xs font-medium px-2 py-0.5 rounded-full";
        badge.style.background = "rgba(9,177,186,0.1)";
        badge.style.color = "var(--primary)";
    } else {
        badge.textContent = "Not Set";
        badge.className = "text-xs font-medium px-2 py-0.5 rounded-full bg-gray-100 text-gray-500";
        badge.style.background = "";
        badge.style.color = "";
    }
    if (calls) calls.textContent = status.calls_today ?? 0;
    const maxSel = document.getElementById("settingsMaxItems");
    if (maxSel && status.max_items) maxSel.value = String(status.max_items);
}

async function loadApifyStatus() {
    try {
        const res = await fetch("/api/apify/status");
        if (res.ok) updateApifyUI(await res.json());
    } catch {}
}

// ── Infinite Scroll ──

function showScrollSkeletons() {
    removeScrollSkeletons();
    const frag = document.createDocumentFragment();
    for (let i = 0; i < 4; i++) {
        const sk = document.createElement("div");
        sk.className = "skeleton rounded-xl h-72 scroll-skeleton";
        frag.appendChild(sk);
    }
    results.appendChild(frag);
}

function removeScrollSkeletons() {
    results.querySelectorAll(".scroll-skeleton").forEach(el => el.remove());
}

function showScrollEnd() {
    const sentinel = document.getElementById("scrollSentinel");
    if (sentinel) sentinel.innerHTML = '<p class="text-sm text-gray-400 py-6">You\'ve seen all available listings for this search</p>';
}

function hideScrollEnd() {
    const sentinel = document.getElementById("scrollSentinel");
    if (sentinel) sentinel.innerHTML = "";
}

const scrollObserver = new IntersectionObserver((entries) => {
    if (!entries[0].isIntersecting) return;
    if (sellerMode) {
        if (sellerHasMore && !sellerLoading) loadSellerStore(sellerSellerId, true);
    } else if (hasMore && !isLoadingMore && currentQuery) {
        doSearch(true);
    }
}, { rootMargin: "350px" });

const sentinel = document.getElementById("scrollSentinel");
if (sentinel) scrollObserver.observe(sentinel);

async function saveApifyToken() {
    const input = document.getElementById("settingsApifyToken");
    const token = input.value.trim();
    try {
        const res = await fetch("/api/apify/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
            body: JSON.stringify({ token }),
        });
        if (res.ok) {
            const status = await res.json();
            updateApifyUI(status);
            input.value = "";
            input.placeholder = status.active ? "Token saved (hidden)" : "Paste your Apify token...";
        }
    } catch {}
}

async function saveApifyMaxItems() {
    const size = parseInt(document.getElementById("settingsMaxItems")?.value ?? "25", 10);
    try {
        await fetch("/api/apify/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
            body: JSON.stringify({ max_items: size }),
        });
    } catch {}
}

loadApifyStatus();

// ── RapidAPI UI ──

function updateRapidApiUI(status) {
    const badge = document.getElementById("rapidapiBadge");
    const calls = document.getElementById("rapidapiCallsToday");
    if (!badge) return;
    if (status.active) {
        badge.textContent = "Active";
        badge.className = "text-xs font-medium px-2 py-0.5 rounded-full bg-green-100 text-green-700";
    } else {
        badge.textContent = "Not Set";
        badge.className = "text-xs font-medium px-2 py-0.5 rounded-full bg-gray-100 text-gray-500";
    }
    if (calls) calls.textContent = status.calls_today || 0;
}

async function loadRapidApiStatus() {
    try {
        const res = await fetch("/api/rapidapi/status");
        if (res.ok) updateRapidApiUI(await res.json());
    } catch {}
}

async function saveRapidApiKey() {
    const input = document.getElementById("rapidapiKeyInput");
    if (!input) return;
    try {
        const res = await fetch("/api/rapidapi/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
            body: JSON.stringify({ key: input.value.trim() }),
        });
        if (res.ok) {
            const status = await res.json();
            updateRapidApiUI(status);
            input.value = "";
        }
    } catch {}
}

document.getElementById("rapidapiSaveBtn")?.addEventListener("click", saveRapidApiKey);
loadRapidApiStatus();
