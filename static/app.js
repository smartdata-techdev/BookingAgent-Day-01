(() => {
  const DEFAULT_TIME_SLOTS = [
    "09:00 - 10:00",
    "10:00 - 11:00",
    "11:00 - 12:00",
    "12:00 - 13:00",
    "14:00 - 15:00",
    "15:00 - 16:00",
    "16:00 - 17:00",
  ];

  // Timezone-safe YYYY-MM-DD arithmetic (uses Temporal.PlainDate when available)
  function getTodayISO() {
    if (typeof Temporal !== "undefined" && Temporal.Now) {
      return Temporal.Now.plainDateISO().toString();
    }
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function addDaysISO(isoDate, days) {
    if (typeof Temporal !== "undefined" && Temporal.PlainDate) {
      return Temporal.PlainDate.from(isoDate).add({ days }).toString();
    }
    const [y, m, d] = isoDate.split("-").map(Number);
    const utcMs = Date.UTC(y, m - 1, d + days);
    return new Date(utcMs).toISOString().slice(0, 10);
  }

  function diffDaysISO(fromIso, toIso) {
    if (typeof Temporal !== "undefined" && Temporal.PlainDate) {
      return Temporal.PlainDate.from(fromIso).until(Temporal.PlainDate.from(toIso)).days;
    }
    const [y1, m1, d1] = fromIso.split("-").map(Number);
    const [y2, m2, d2] = toIso.split("-").map(Number);
    return Math.round((Date.UTC(y2, m2 - 1, d2) - Date.UTC(y1, m1 - 1, d1)) / 86400000);
  }

  const initialToday = getTodayISO();
  const state = {
    sessionId: null,
    sessions: [],
    isSending: false,
    minDate: initialToday,
    maxDate: addDaysISO(initialToday, 15),
    timeSlots: [...DEFAULT_TIME_SLOTS],
    activePickerTab: "hotel",
  };

  const els = {
    sidebar: document.getElementById("sidebar"),
    backdrop: document.getElementById("sidebar-backdrop"),
    openSidebarBtn: document.getElementById("open-sidebar-btn"),
    closeSidebarBtn: document.getElementById("close-sidebar-btn"),
    newChatBtn: document.getElementById("new-chat-btn"),
    sessionList: document.getElementById("session-list"),
    bookingsList: document.getElementById("bookings-list"),
    bookingsCount: document.getElementById("bookings-count"),
    themeToggleBtn: document.getElementById("theme-toggle-btn"),
    errorBanner: document.getElementById("error-banner"),
    errorBannerText: document.getElementById("error-banner-text"),
    dismissErrorBtn: document.getElementById("dismiss-error-btn"),
    messagesContainer: document.getElementById("messages-container"),
    welcomeState: document.getElementById("welcome-state"),
    messageList: document.getElementById("message-list"),
    quickPickerPanel: document.getElementById("quick-picker-panel"),
    quickPickerBody: document.getElementById("quick-picker-body"),
    openPickerBtn: document.getElementById("open-picker-btn"),
    closePickerBtn: document.getElementById("close-picker-btn"),
    chatForm: document.getElementById("chat-form"),
    chatInput: document.getElementById("chat-input"),
    sendBtn: document.getElementById("send-btn"),
    srAnnouncer: document.getElementById("sr-announcer"),
  };

  // --- Theme toggle ---
  const themeMeta = document.querySelector('meta[name="color-scheme"]');
  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

  function getStoredScheme() {
    try {
      const value = localStorage.getItem("color-scheme");
      return value === "light" || value === "dark" ? value : null;
    } catch (_) {
      return null;
    }
  }

  function applyScheme(value) {
    themeMeta.content = value ?? "light dark";
  }

  els.themeToggleBtn.addEventListener("click", () => {
    const systemScheme = darkMedia.matches ? "dark" : "light";
    const currentRendered = getStoredScheme() ?? systemScheme;
    const target = currentRendered === "dark" ? "light" : "dark";

    try {
      if (target === systemScheme) {
        localStorage.removeItem("color-scheme");
        applyScheme(null);
      } else {
        localStorage.setItem("color-scheme", target);
        applyScheme(target);
      }
    } catch (_) {
      applyScheme(target);
    }
  });

  window.addEventListener("storage", (event) => {
    if (event.key === "color-scheme") {
      applyScheme(getStoredScheme());
    }
  });

  // --- Mobile drawer controls ---
  function setSidebarOpen(isOpen) {
    els.sidebar.classList.toggle("is-open", isOpen);
    els.backdrop.hidden = !isOpen;
    els.openSidebarBtn.setAttribute("aria-expanded", String(isOpen));
  }

  els.openSidebarBtn.addEventListener("click", () => setSidebarOpen(true));
  els.closeSidebarBtn.addEventListener("click", () => setSidebarOpen(false));
  els.backdrop.addEventListener("click", () => setSidebarOpen(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (els.sidebar.classList.contains("is-open")) {
        setSidebarOpen(false);
      }
      if (!els.quickPickerPanel.hidden) {
        setQuickPickerOpen(false);
      }
    }
  });

  function updateSendButtonState() {
    const hasText = els.chatInput.value.trim().length > 0;
    els.sendBtn.disabled = state.isSending || !hasText;
  }

  // --- Safe markdown-lite DOM renderer ---
  function appendInlineTokens(parent, text) {
    const tokenPattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
    let lastIndex = 0;
    for (const match of text.matchAll(tokenPattern)) {
      const idx = match.index ?? 0;
      if (idx > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, idx)));
      }
      const token = match[0];
      if (token.startsWith("**") && token.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = token.slice(2, -2);
        parent.appendChild(strong);
      } else if (token.startsWith("`") && token.endsWith("`")) {
        const code = document.createElement("code");
        code.textContent = token.slice(1, -1);
        parent.appendChild(code);
      }
      lastIndex = idx + token.length;
    }
    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function renderFormattedText(container, text) {
    const lines = String(text || "").split("\n");
    let currentList = null;
    let currentListTag = null;
    let currentParagraph = null;

    function flushParagraph() {
      if (currentParagraph) {
        container.appendChild(currentParagraph);
        currentParagraph = null;
      }
    }

    function flushList() {
      if (currentList) {
        container.appendChild(currentList);
        currentList = null;
        currentListTag = null;
      }
    }

    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      const bulletMatch = line.match(/^\s*[-*]\s+(.*)$/);
      const numberedMatch = line.match(/^\s*\d+\.\s+(.*)$/);

      if (!line.trim()) {
        flushParagraph();
        flushList();
        continue;
      }

      if (bulletMatch || numberedMatch) {
        flushParagraph();
        const tag = bulletMatch ? "ul" : "ol";
        if (currentListTag !== tag) {
          flushList();
          currentList = document.createElement(tag);
          currentListTag = tag;
        }
        const li = document.createElement("li");
        appendInlineTokens(li, (bulletMatch || numberedMatch)[1]);
        currentList.appendChild(li);
        continue;
      }

      flushList();
      if (!currentParagraph) {
        currentParagraph = document.createElement("p");
      } else {
        currentParagraph.appendChild(document.createElement("br"));
      }
      appendInlineTokens(currentParagraph, line);
    }

    flushParagraph();
    flushList();
  }

  // --- Interactive Calendar & 1-Hour Slot Picker ---
  function buildPickerCard(widget, onSubmitText) {
    const minDate = widget.min_date || state.minDate;
    const maxDate = widget.max_date || state.maxDate;
    const card = document.createElement("div");
    card.className = "picker-card";

    if (widget.type === "hotel_dates") {
      const title = document.createElement("p");
      title.className = "picker-card-title";
      title.textContent = "Select hotel stay dates (next 15 days)";

      const row = document.createElement("div");
      row.className = "picker-fields-row";

      const fromWrap = document.createElement("div");
      fromWrap.className = "picker-field";
      const fromId = `from-${Math.random().toString(36).slice(2, 8)}`;
      const fromLabel = document.createElement("label");
      fromLabel.className = "picker-label";
      fromLabel.htmlFor = fromId;
      fromLabel.textContent = "From (Check-in)";
      const fromInput = document.createElement("input");
      fromInput.id = fromId;
      fromInput.type = "date";
      fromInput.className = "picker-date-input";
      fromInput.min = minDate;
      fromInput.max = addDaysISO(maxDate, -1);
      fromInput.value = addDaysISO(minDate, 1);
      fromWrap.append(fromLabel, fromInput);

      const toWrap = document.createElement("div");
      toWrap.className = "picker-field";
      const toId = `to-${Math.random().toString(36).slice(2, 8)}`;
      const toLabel = document.createElement("label");
      toLabel.className = "picker-label";
      toLabel.htmlFor = toId;
      toLabel.textContent = "To (Check-out)";
      const toInput = document.createElement("input");
      toInput.id = toId;
      toInput.type = "date";
      toInput.className = "picker-date-input";
      toInput.min = addDaysISO(fromInput.value, 1);
      toInput.max = maxDate;
      toInput.value = addDaysISO(fromInput.value, 1);
      toWrap.append(toLabel, toInput);

      row.append(fromWrap, toWrap);

      const actions = document.createElement("div");
      actions.className = "picker-actions";
      const summary = document.createElement("span");
      summary.className = "picker-summary";
      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "picker-apply-btn";
      applyBtn.textContent = "Use these dates";

      function syncHotelRange() {
        const fromVal = fromInput.value;
        if (!fromVal) {
          applyBtn.disabled = true;
          summary.textContent = "Pick a check-in date";
          return;
        }
        const nextMinTo = addDaysISO(fromVal, 1);
        toInput.min = nextMinTo;
        if (!toInput.value || toInput.value <= fromVal) {
          toInput.value = nextMinTo <= maxDate ? nextMinTo : maxDate;
        }
        const nights = diffDaysISO(fromVal, toInput.value);
        if (nights < 1) {
          applyBtn.disabled = true;
          summary.textContent = "Check-out must be after check-in";
        } else {
          applyBtn.disabled = false;
          summary.textContent = `${nights} night${nights > 1 ? "s" : ""} (${fromVal} → ${toInput.value})`;
        }
      }

      fromInput.addEventListener("change", syncHotelRange);
      toInput.addEventListener("change", syncHotelRange);
      syncHotelRange();

      applyBtn.addEventListener("click", () => {
        const nights = diffDaysISO(fromInput.value, toInput.value);
        if (nights >= 1) {
          onSubmitText(`From ${fromInput.value} to ${toInput.value} (${nights} night${nights > 1 ? "s" : ""})`);
        }
      });

      actions.append(summary, applyBtn);
      card.append(title, row, actions);
      return card;
    }

    if (widget.type === "appointment_datetime") {
      const title = document.createElement("p");
      title.className = "picker-card-title";
      title.textContent = "Select appointment date & 1-hour time slot (next 15 days)";

      const row = document.createElement("div");
      row.className = "picker-fields-row";

      const dateWrap = document.createElement("div");
      dateWrap.className = "picker-field";
      const dateId = `apt-date-${Math.random().toString(36).slice(2, 8)}`;
      const dateLabel = document.createElement("label");
      dateLabel.className = "picker-label";
      dateLabel.htmlFor = dateId;
      dateLabel.textContent = "Appointment Date";
      const dateInput = document.createElement("input");
      dateInput.id = dateId;
      dateInput.type = "date";
      dateInput.className = "picker-date-input";
      dateInput.min = minDate;
      dateInput.max = maxDate;
      dateInput.value = widget.default_date || addDaysISO(minDate, 1);
      dateWrap.append(dateLabel, dateInput);
      row.appendChild(dateWrap);

      const slotsLabel = document.createElement("span");
      slotsLabel.className = "picker-label";
      slotsLabel.textContent = "1-Hour Time Range";

      const slotGrid = document.createElement("div");
      slotGrid.className = "slot-grid";

      let availableSlots = Array.isArray(widget.slots) && widget.slots.length > 0
        ? widget.slots
        : state.timeSlots;
      let selectedSlot = availableSlots[0] || "";

      const actions = document.createElement("div");
      actions.className = "picker-actions";
      const summary = document.createElement("span");
      summary.className = "picker-summary";
      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "picker-apply-btn";
      applyBtn.textContent = "Select date & slot";

      function syncSummary() {
        if (!dateInput.value || !selectedSlot) {
          applyBtn.disabled = true;
          summary.textContent = "Choose a date and 1-hour slot";
        } else {
          applyBtn.disabled = false;
          summary.textContent = `${dateInput.value} · ${selectedSlot}`;
        }
      }

      function renderSlotButtons() {
        slotGrid.textContent = "";
        for (const slot of state.timeSlots) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "slot-pill";
          btn.textContent = slot;
          const isAvailable = availableSlots.includes(slot);
          btn.disabled = !isAvailable;
          btn.setAttribute("aria-pressed", String(slot === selectedSlot && isAvailable));
          btn.addEventListener("click", () => {
            selectedSlot = slot;
            renderSlotButtons();
            syncSummary();
          });
          slotGrid.appendChild(btn);
        }
      }

      dateInput.addEventListener("change", async () => {
        if (widget.hospital && widget.department && dateInput.value) {
          try {
            const params = new URLSearchParams({
              hospital: widget.hospital,
              department: widget.department,
              date: dateInput.value,
            });
            const resp = await fetch(`/api/slots?${params.toString()}`);
            if (resp.ok) {
              const data = await resp.json();
              if (data.status === "ok" && Array.isArray(data.available_slots)) {
                availableSlots = data.available_slots;
                if (!availableSlots.includes(selectedSlot)) {
                  selectedSlot = availableSlots[0] || "";
                }
                renderSlotButtons();
              }
            }
          } catch (_) {}
        }
        syncSummary();
      });

      renderSlotButtons();
      syncSummary();

      applyBtn.addEventListener("click", () => {
        if (dateInput.value && selectedSlot) {
          onSubmitText(`Date ${dateInput.value}, time slot ${selectedSlot}`);
        }
      });

      actions.append(summary, applyBtn);
      card.append(title, row, slotsLabel, slotGrid, actions);
      return card;
    }

    // Flight date, time window, and cabin class picker
    const title = document.createElement("p");
    title.className = "picker-card-title";
    title.textContent = "Select flight date, time & cabin class (next 15 days)";

    const row = document.createElement("div");
    row.className = "picker-fields-row";

    const dateWrap = document.createElement("div");
    dateWrap.className = "picker-field";
    const fDateId = `flt-date-${Math.random().toString(36).slice(2, 8)}`;
    const dateLabel = document.createElement("label");
    dateLabel.className = "picker-label";
    dateLabel.htmlFor = fDateId;
    dateLabel.textContent = "Departure Date";
    const dateInput = document.createElement("input");
    dateInput.id = fDateId;
    dateInput.type = "date";
    dateInput.className = "picker-date-input";
    dateInput.min = minDate;
    dateInput.max = maxDate;
    dateInput.value = addDaysISO(minDate, 1);
    dateWrap.append(dateLabel, dateInput);
    row.appendChild(dateWrap);

    let selectedTimeWindow = "morning";
    let selectedCabin = "economy";

    const timeLabel = document.createElement("span");
    timeLabel.className = "picker-label";
    timeLabel.textContent = "Time Window";
    const timeGrid = document.createElement("div");
    timeGrid.className = "slot-grid";
    const timeOptions = [
      { id: "morning", label: "Morning" },
      { id: "afternoon", label: "Afternoon" },
      { id: "evening", label: "Evening" },
      { id: "", label: "Any time" },
    ];

    const cabinLabel = document.createElement("span");
    cabinLabel.className = "picker-label";
    cabinLabel.textContent = "Cabin Class";
    const cabinGrid = document.createElement("div");
    cabinGrid.className = "slot-grid";
    const cabinOptions = [
      { id: "economy", label: "Economy" },
      { id: "premium_economy", label: "Premium Economy" },
      { id: "business", label: "Business" },
      { id: "first", label: "First" },
    ];

    const actions = document.createElement("div");
    actions.className = "picker-actions";
    const summary = document.createElement("span");
    summary.className = "picker-summary";
    const applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "picker-apply-btn";
    applyBtn.textContent = "Use flight details";

    function renderOptionGroup(container, options, currentVal, onPick) {
      container.textContent = "";
      for (const opt of options) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "slot-pill";
        btn.textContent = opt.label;
        btn.setAttribute("aria-pressed", String(opt.id === currentVal));
        btn.addEventListener("click", () => onPick(opt.id));
        container.appendChild(btn);
      }
    }

    function syncFlightSummary() {
      const timeText = selectedTimeWindow || "any time";
      summary.textContent = `${dateInput.value} · ${timeText} · ${selectedCabin.replace("_", " ")}`;
      applyBtn.disabled = !dateInput.value;
    }

    function refreshFlightPills() {
      renderOptionGroup(timeGrid, timeOptions, selectedTimeWindow, (val) => {
        selectedTimeWindow = val;
        refreshFlightPills();
        syncFlightSummary();
      });
      renderOptionGroup(cabinGrid, cabinOptions, selectedCabin, (val) => {
        selectedCabin = val;
        refreshFlightPills();
        syncFlightSummary();
      });
    }

    dateInput.addEventListener("change", syncFlightSummary);
    refreshFlightPills();
    syncFlightSummary();

    applyBtn.addEventListener("click", () => {
      if (!dateInput.value) return;
      const timePart = selectedTimeWindow ? `${selectedTimeWindow} ` : "";
      onSubmitText(`Date ${dateInput.value}, ${timePart}${selectedCabin.replace("_", " ")} class`);
    });

    actions.append(summary, applyBtn);
    card.append(title, row, timeLabel, timeGrid, cabinLabel, cabinGrid, actions);
    return card;
  }

  function renderQuickPicker() {
    els.quickPickerBody.textContent = "";
    const typeMap = {
      hotel: "hotel_dates",
      hospital: "appointment_datetime",
      flight: "flight_datetime",
    };
    const card = buildPickerCard(
      { type: typeMap[state.activePickerTab] || "hotel_dates" },
      (formattedText) => {
        setQuickPickerOpen(false);
        sendMessage(formattedText);
      }
    );
    els.quickPickerBody.appendChild(card);
  }

  function setQuickPickerOpen(isOpen) {
    els.quickPickerPanel.hidden = !isOpen;
    els.openPickerBtn.setAttribute("aria-expanded", String(isOpen));
    if (isOpen) {
      renderQuickPicker();
    }
  }

  els.openPickerBtn.addEventListener("click", () => {
    setQuickPickerOpen(els.quickPickerPanel.hidden);
  });
  els.closePickerBtn.addEventListener("click", () => setQuickPickerOpen(false));

  document.querySelectorAll(".picker-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.activePickerTab = tab.dataset.pickerTab || "hotel";
      document.querySelectorAll(".picker-tab").forEach((t) => {
        t.setAttribute("aria-selected", String(t === tab));
      });
      renderQuickPicker();
    });
  });

  // Only show structured cards for final booking actions during the booking step
  function buildBookingReceipts(toolEvents) {
    if (!Array.isArray(toolEvents) || toolEvents.length === 0) return null;
    const receipts = [];

    for (const evt of toolEvents) {
      const res = evt.result || {};
      if (evt.tool === "book_hotel") {
        if (res.status === "confirmed" && res.booking) {
          const b = res.booking;
          const dateRange = b.check_out_date
            ? `${b.check_in_date} → ${b.check_out_date}`
            : b.check_in_date;
          receipts.push({
            tone: "confirmed",
            statusLabel: "Hotel Confirmed",
            ref: b.booking_ref,
            detail: `${b.hotel_name} (${b.room_class}) · ${dateRange} · ${b.nights} night(s)`,
          });
        } else if (res.status === "rejected" || res.status === "unavailable") {
          receipts.push({
            tone: "rejected",
            statusLabel: "Hotel Not Booked",
            ref: res.city || "",
            detail: res.reason || res.message || "Unable to complete hotel booking.",
          });
        }
      } else if (evt.tool === "book_flight") {
        if (res.status === "confirmed" && res.flight_booking) {
          const f = res.flight_booking;
          receipts.push({
            tone: "confirmed",
            statusLabel: "Flight Confirmed",
            ref: f.booking_ref,
            detail: `${f.airline} ${f.flight_number} (${f.origin} → ${f.destination}) · ${f.departure_date} at ${f.departure_time} · ${f.cabin_class}`,
          });
        } else if (res.status === "unavailable") {
          receipts.push({
            tone: "rejected",
            statusLabel: "Flight Unavailable",
            ref: "",
            detail: res.message || "No seats remaining for that flight.",
          });
        }
      } else if (evt.tool === "book_appointment") {
        if (res.status === "confirmed" && res.appointment) {
          const a = res.appointment;
          receipts.push({
            tone: "confirmed",
            statusLabel: "Appointment Confirmed",
            ref: a.booking_ref,
            detail: `${a.hospital} · ${a.department} · ${a.appointment_date} (${a.appointment_time})`,
          });
        } else if (res.status === "unavailable") {
          receipts.push({
            tone: "rejected",
            statusLabel: "Slot Unavailable",
            ref: "",
            detail: res.message || "That appointment slot is already taken.",
          });
        }
      }
    }

    if (receipts.length === 0) return null;

    const wrap = document.createElement("div");
    wrap.className = "booking-receipts";
    for (const item of receipts) {
      const card = document.createElement("div");
      card.className = `booking-receipt ${item.tone}`;

      const header = document.createElement("div");
      header.className = "receipt-header";
      const status = document.createElement("span");
      status.className = "receipt-status";
      status.textContent = item.statusLabel;
      const ref = document.createElement("span");
      ref.className = "receipt-ref";
      ref.textContent = item.ref;
      header.append(status, ref);

      const detail = document.createElement("p");
      detail.className = "receipt-detail";
      detail.textContent = item.detail;

      card.append(header, detail);
      wrap.appendChild(card);
    }
    return wrap;
  }

  function showError(message) {
    if (!message) {
      els.errorBanner.hidden = true;
      els.errorBannerText.textContent = "";
      return;
    }
    els.errorBannerText.textContent = message;
    els.errorBanner.hidden = false;
  }

  els.dismissErrorBtn.addEventListener("click", () => showError(""));

  function scrollToBottom() {
    els.messagesContainer.scrollTop = els.messagesContainer.scrollHeight;
  }

  function appendMessageRow(role, content, toolEvents = [], uiWidget = null) {
    els.welcomeState.hidden = true;

    const row = document.createElement("div");
    row.className = `msg-row ${role}`;

    if (role === "assistant") {
      const avatar = document.createElement("div");
      avatar.className = "msg-avatar";
      avatar.setAttribute("aria-hidden", "true");
      avatar.textContent = "AI";
      row.appendChild(avatar);
    }

    const stack = document.createElement("div");
    stack.className = "msg-stack";

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    renderFormattedText(bubble, content);
    stack.appendChild(bubble);

    if (role === "assistant") {
      const receipts = buildBookingReceipts(toolEvents);
      if (receipts) {
        stack.appendChild(receipts);
      }
      if (uiWidget && uiWidget.type) {
        const picker = buildPickerCard(uiWidget, (selectedText) => {
          sendMessage(selectedText);
        });
        stack.appendChild(picker);
      }
    }

    row.appendChild(stack);
    els.messageList.appendChild(row);
    scrollToBottom();
    return row;
  }

  function appendInlineErrorRow(message, retryText) {
    const row = document.createElement("div");
    row.className = "msg-row assistant";

    const avatar = document.createElement("div");
    avatar.className = "msg-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "AI";
    row.appendChild(avatar);

    const stack = document.createElement("div");
    stack.className = "msg-stack";

    const card = document.createElement("div");
    card.className = "msg-error-card";
    card.setAttribute("role", "alert");

    const text = document.createElement("span");
    text.textContent = message;
    card.appendChild(text);

    if (retryText) {
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "retry-btn";
      retryBtn.textContent = "Retry";
      retryBtn.addEventListener("click", () => {
        row.remove();
        sendMessage(retryText, { skipUserBubble: true });
      });
      card.appendChild(retryBtn);
    }

    stack.appendChild(card);
    row.appendChild(stack);
    els.messageList.appendChild(row);
    scrollToBottom();
  }

  function appendTypingIndicator() {
    els.welcomeState.hidden = true;
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    row.dataset.typing = "true";

    const avatar = document.createElement("div");
    avatar.className = "msg-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "AI";
    row.appendChild(avatar);

    const stack = document.createElement("div");
    stack.className = "msg-stack";

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    const dots = document.createElement("div");
    dots.className = "typing-dots";
    dots.setAttribute("aria-label", "Concierge is typing");
    for (let i = 0; i < 3; i += 1) {
      dots.appendChild(document.createElement("span"));
    }
    bubble.appendChild(dots);
    stack.appendChild(bubble);
    row.appendChild(stack);

    els.messageList.appendChild(row);
    scrollToBottom();
    return row;
  }

  function renderSessions() {
    els.sessionList.textContent = "";
    if (state.sessions.length === 0) {
      const li = document.createElement("li");
      li.className = "empty-muted";
      li.textContent = "No conversations yet.";
      els.sessionList.appendChild(li);
      return;
    }

    for (const s of state.sessions) {
      const li = document.createElement("li");
      li.className = "session-item";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-btn";
      btn.textContent = s.title || "New Chat";
      if (s.id === state.sessionId) {
        btn.setAttribute("aria-current", "true");
      }
      btn.addEventListener("click", () => loadSession(s.id));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "session-delete-btn";
      delBtn.setAttribute("aria-label", `Delete conversation ${s.title || "New Chat"}`);
      delBtn.textContent = "×";
      delBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        deleteSession(s.id);
      });

      li.append(btn, delBtn);
      els.sessionList.appendChild(li);
    }
  }

  function renderBookings(data) {
    const hotels = data.hotel_bookings || [];
    const flights = data.flight_bookings || [];
    const appointments = data.hospital_appointments || [];
    const total = hotels.length + flights.length + appointments.length;
    els.bookingsCount.textContent = String(total);
    els.bookingsList.textContent = "";

    if (total === 0) {
      const empty = document.createElement("p");
      empty.className = "empty-muted";
      empty.textContent = "No reservations yet.";
      els.bookingsList.appendChild(empty);
      return;
    }

    for (const h of hotels) {
      const card = document.createElement("article");
      card.className = "booking-card";

      const top = document.createElement("div");
      top.className = "booking-card-top";
      const ref = document.createElement("span");
      ref.className = "booking-ref";
      ref.textContent = h.booking_ref;
      const kind = document.createElement("span");
      kind.className = "booking-kind";
      kind.textContent = "Hotel";
      top.append(ref, kind);

      const title = document.createElement("p");
      title.className = "booking-title";
      title.textContent = `${h.hotel_name} (${h.city})`;

      const dateSpan = h.check_out_date
        ? `${h.check_in_date} → ${h.check_out_date}`
        : h.check_in_date;
      const meta = document.createElement("p");
      meta.className = "booking-meta";
      meta.textContent = `${h.room_class || "Standard"} · ${dateSpan} · ${h.nights} night(s)`;

      card.append(top, title, meta);
      els.bookingsList.appendChild(card);
    }

    for (const f of flights) {
      const card = document.createElement("article");
      card.className = "booking-card";

      const top = document.createElement("div");
      top.className = "booking-card-top";
      const ref = document.createElement("span");
      ref.className = "booking-ref";
      ref.textContent = f.booking_ref;
      const kind = document.createElement("span");
      kind.className = "booking-kind";
      kind.textContent = "Flight";
      top.append(ref, kind);

      const title = document.createElement("p");
      title.className = "booking-title";
      title.textContent = `${f.airline} ${f.flight_number} (${f.origin} → ${f.destination})`;

      const meta = document.createElement("p");
      meta.className = "booking-meta";
      meta.textContent = `${f.cabin_class} · ${f.departure_date} ${f.departure_time} · ${f.currency} ${f.price}`;

      card.append(top, title, meta);
      els.bookingsList.appendChild(card);
    }

    for (const a of appointments) {
      const card = document.createElement("article");
      card.className = "booking-card";

      const top = document.createElement("div");
      top.className = "booking-card-top";
      const ref = document.createElement("span");
      ref.className = "booking-ref";
      ref.textContent = a.booking_ref;
      const kind = document.createElement("span");
      kind.className = "booking-kind";
      kind.textContent = "Hospital";
      top.append(ref, kind);

      const title = document.createElement("p");
      title.className = "booking-title";
      title.textContent = `${a.hospital}`;

      const meta = document.createElement("p");
      meta.className = "booking-meta";
      meta.textContent = `${a.department} · ${a.appointment_date} (${a.appointment_time})`;

      card.append(top, title, meta);
      els.bookingsList.appendChild(card);
    }
  }

  async function refreshSessions() {
    try {
      const resp = await fetch("/api/sessions");
      if (!resp.ok) return;
      const data = await resp.json();
      state.sessions = data.sessions || [];
      renderSessions();
    } catch (_) {}
  }

  async function refreshBookings() {
    try {
      const resp = await fetch("/api/bookings");
      if (!resp.ok) return;
      const data = await resp.json();
      renderBookings(data);
    } catch (_) {}
  }

  async function loadSession(sessionId) {
    showError("");
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
    if (!resp.ok) {
      showError("Could not load that conversation.");
      return;
    }
    const data = await resp.json();
    state.sessionId = data.id;
    els.messageList.textContent = "";

    const msgs = data.messages || [];
    if (msgs.length === 0) {
      els.welcomeState.hidden = false;
    } else {
      msgs.forEach((msg, idx) => {
        const isLast = idx === msgs.length - 1;
        appendMessageRow(
          msg.role,
          msg.content,
          msg.tool_events,
          isLast ? msg.ui_widget : null
        );
      });
    }
    renderSessions();
    setSidebarOpen(false);
    els.chatInput.focus();
  }

  async function deleteSession(sessionId) {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    });
    if (!resp.ok) return;

    if (state.sessionId === sessionId) {
      state.sessionId = null;
      els.messageList.textContent = "";
      els.welcomeState.hidden = false;
    }
    await refreshSessions();
  }

  async function startNewChat() {
    showError("");
    const resp = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "New Chat" }),
    });
    if (!resp.ok) return;
    const data = await resp.json();
    state.sessionId = data.id;
    els.messageList.textContent = "";
    els.welcomeState.hidden = false;
    await refreshSessions();
    setSidebarOpen(false);
    els.chatInput.focus();
  }

  async function sendMessage(text, options = {}) {
    const trimmed = text.trim();
    if (!trimmed || state.isSending) {
      els.chatInput.focus();
      return;
    }

    showError("");
    state.isSending = true;
    updateSendButtonState();

    // Remove older inline pickers once user moves forward
    els.messageList.querySelectorAll(".picker-card").forEach((el) => el.remove());

    if (!options.skipUserBubble) {
      appendMessageRow("user", trimmed);
      els.chatInput.value = "";
      updateSendButtonState();
    }

    const typingRow = appendTypingIndicator();

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: state.sessionId,
          message: trimmed,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      typingRow.remove();

      if (!resp.ok) {
        appendInlineErrorRow(
          data.detail || "Something went wrong while getting a response. Please try again.",
          trimmed
        );
        return;
      }

      state.sessionId = data.session_id;
      appendMessageRow(
        "assistant",
        data.reply,
        data.tool_events || [],
        data.ui_widget || null
      );
      els.srAnnouncer.textContent = String(data.reply || "").replace(/[*`]/g, "");
      if (data.bookings) {
        renderBookings(data.bookings);
      } else {
        await refreshBookings();
      }
      await refreshSessions();
    } catch (_) {
      typingRow.remove();
      appendInlineErrorRow(
        "Unable to reach the server. Check that it is running and try again.",
        trimmed
      );
    } finally {
      state.isSending = false;
      updateSendButtonState();
      els.chatInput.focus();
    }
  }

  // IME-safe Enter-to-submit
  els.chatInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.isComposing || event.keyCode === 229) {
        return;
      }
      els.chatForm.requestSubmit();
    }
  });

  els.chatInput.addEventListener("input", updateSendButtonState);

  els.chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(els.chatInput.value);
  });

  els.newChatBtn.addEventListener("click", startNewChat);

  document.querySelectorAll(".starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.dataset.prompt || "";
      sendMessage(prompt);
    });
  });

  async function init() {
    updateSendButtonState();
    try {
      const healthResp = await fetch("/api/health");
      if (healthResp.ok) {
        const health = await healthResp.json();
        if (health.min_date) state.minDate = health.min_date;
        if (health.max_date) state.maxDate = health.max_date;
        if (Array.isArray(health.time_slots) && health.time_slots.length > 0) {
          state.timeSlots = health.time_slots;
        }
      }
    } catch (_) {}
    await Promise.all([refreshSessions(), refreshBookings()]);
    els.chatInput.focus();
  }

  init();
})();
