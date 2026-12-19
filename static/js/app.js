(() => {
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
    const titles = {
        dashboard: ["Dashboard", "Live weather information"],
        assistant: ["AI Assistant", "Ask about weather and general topics"],
        "email-config": ["Email Configuration", "Gmail SMTP and weather reports"],
        scheduler: ["Automation Scheduler", "Daily weather email schedule"]
    };
    let currentLocation = null;
    let liveWeather = null;
    let chatHistory = [];
    let scheduleJobId = null;

    const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
    async function api(url, options = {}) {
        const headers = { ...(options.headers || {}) };
        if (options.method && options.method !== "GET") headers["X-CSRF-Token"] = csrfToken;
        if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
        const res = await fetch(url, { ...options, headers });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || data.message || `Request failed (${res.status})`);
        return data;
    }
    function alert(msg, type = "danger") {
        const area = document.getElementById("globalAlert");
        area.innerHTML = `<div class="app-alert ${type}">${esc(msg)}</div>`;
    }
    function result(id, msg, type = "info") {
        document.getElementById(id).innerHTML = `<div class="inline-result ${type}">${esc(msg)}</div>`;
    }
    function switchSection(name) {
        document.querySelectorAll(".wm-nav-link").forEach(b => b.classList.toggle("active", b.dataset.section === name));
        document.querySelectorAll(".wm-section").forEach(s => s.classList.toggle("active", s.id === `sec-${name}`));
        document.getElementById("pageTitle").textContent = titles[name][0];
        document.getElementById("pageSubtitle").textContent = titles[name][1];
        document.getElementById("sidebar").classList.remove("open");
        if (name === "scheduler") loadSchedule();
        if (name === "email-config") loadEmailStatus();
    }
    document.querySelectorAll(".wm-nav-link").forEach(b => b.addEventListener("click", () => switchSection(b.dataset.section)));
    document.getElementById("mobileMenu").addEventListener("click", () => document.getElementById("sidebar").classList.toggle("open"));

    function setLoading(on) {
        document.getElementById("weatherLoading").classList.toggle("d-none", !on);
        document.getElementById("btnRefreshWeather").disabled = on;
    }
    function renderWeather(res) {
        const data = res.data;
        if (!data || !data.current) throw new Error(res.error || "Weather data unavailable.");
        liveWeather = data;
        const c = data.current;
        document.getElementById("dashLocation").textContent = currentLocation?.display_name || "Selected location";
        document.getElementById("dashTemp").textContent = c.temperature_c != null ? `${c.temperature_c}°C` : "Unavailable";
        document.getElementById("dashHumidity").textContent = c.humidity_pct != null ? `${c.humidity_pct}%` : "Unavailable";
        document.getElementById("dashWind").textContent = c.wind_speed_kmh != null ? `${c.wind_speed_kmh} km/h` : "Unavailable";
        document.getElementById("dashCondition").textContent = c.condition || "Unavailable";
        document.getElementById("dashRain").textContent = c.precipitation_probability_pct != null ? `${c.precipitation_probability_pct}%` : "Unavailable";
        document.getElementById("lastUpdated").textContent = `Last updated: ${res.is_cached ? "Cached " : ""}${new Date().toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"})}`;
        document.getElementById("weatherError").classList.add("d-none");
    }
    async function fetchWeather(lat, lon, force = false) {
        setLoading(true);
        document.getElementById("weatherError").classList.add("d-none");
        try {
            const res = await api(`/api/weather${force ? "?refresh=1" : ""}&lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
            renderWeather(res);
        } catch (e) {
            const box = document.getElementById("weatherError");
            box.textContent = e.message;
            box.classList.remove("d-none");
        } finally {
            setLoading(false);
        }
    }
    async function activateLocation(loc) {
        const saved = await api("/api/location/save", { method:"POST", body:JSON.stringify({
            latitude: loc.latitude, longitude: loc.longitude, city: loc.city || loc.name || loc.display_name,
            display_name: loc.display_name || loc.name, country: loc.country || "", timezone: loc.timezone || "Asia/Kolkata",
            location_mode: loc.location_mode || "manual"
        })});
        currentLocation = saved.location;
        await fetchWeather(saved.location.latitude, saved.location.longitude, true);
    }
    async function searchCity() {
        const query = document.getElementById("citySearch").value.trim();
        if (!query) return alert("Enter a city name.");
        try {
            const res = await api("/api/location/search", { method:"POST", body:JSON.stringify({ city: query }) });
            if (!res.results?.length) return alert(res.error || "City not found.");
            const r = res.results[0];
            await activateLocation({
                latitude:r.latitude, longitude:r.longitude, name:r.name,
                display_name:[r.name,r.admin1,r.country].filter(Boolean).join(", "),
                country:r.country, timezone:r.timezone || "Asia/Kolkata"
            });
        } catch (e) { alert(e.message); }
    }
    document.getElementById("btnSearchCity").addEventListener("click", searchCity);
    document.getElementById("citySearch").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); searchCity(); } });
    document.getElementById("btnCurrentLocation").addEventListener("click", () => {
        if (!navigator.geolocation) return alert("Geolocation is not supported by this browser.");
        navigator.geolocation.getCurrentPosition(async pos => {
            try {
                const details = await api("/api/location/reverse", { method:"POST", body:JSON.stringify({ latitude:pos.coords.latitude, longitude:pos.coords.longitude }) });
                const loc = details.location;
                loc.location_mode = "automatic";
                loc.display_name = [loc.city,loc.state,loc.country].filter(Boolean).join(", ") || "Current location";
                await activateLocation(loc);
            } catch (e) { alert(e.message); }
        }, () => alert("Location permission was denied."));
    });
    document.getElementById("btnRefreshWeather").addEventListener("click", () => {
        if (currentLocation) fetchWeather(currentLocation.latitude, currentLocation.longitude, true);
        else if (liveWeather) fetchWeather(11.0168,76.9558,true);
    });

    async function initialiseDashboard() {
        try {
            const overview = await api("/api/overview");
            currentLocation = overview.status.active_location;
            if (!currentLocation) {
                await activateLocation({ latitude:11.0168, longitude:76.9558, city:"Coimbatore", name:"Coimbatore",
                    display_name:"Coimbatore, Tamil Nadu, India", country:"India", timezone:"Asia/Kolkata" });
            } else {
                await fetchWeather(currentLocation.latitude,currentLocation.longitude,true);
            }
        } catch (e) { alert(e.message); }
    }

    document.getElementById("chatForm").addEventListener("submit", async e => {
        e.preventDefault();
        const input = document.getElementById("chatInput");
        const message = input.value.trim();
        if (!message) return;
        const box = document.getElementById("chatMessages");
        box.insertAdjacentHTML("beforeend", `<div class="chat-message user">${esc(message)}</div>`);
        chatHistory.push({role:"user",content:message});
        input.value = "";
        const loading = document.createElement("div");
        loading.className = "chat-message assistant loading";
        loading.textContent = "Thinking...";
        box.appendChild(loading);
        box.scrollTop = box.scrollHeight;
        try {
            const res = await api("/api/ai/chat",{method:"POST",body:JSON.stringify({message,history:chatHistory.slice(0,-1)})});
            loading.remove();
            box.insertAdjacentHTML("beforeend", `<div class="chat-message assistant">${esc(res.reply).replace(/\n/g,"<br>")}</div>`);
            chatHistory.push({role:"assistant",content:res.reply});
        } catch (err) {
            loading.remove();
            box.insertAdjacentHTML("beforeend", `<div class="chat-message assistant error">${esc(err.message)}</div>`);
        }
        box.scrollTop = box.scrollHeight;
    });
    document.getElementById("btnClearChat").addEventListener("click", () => {
        chatHistory = [];
        document.getElementById("chatMessages").innerHTML = '<div class="chat-message assistant">Chat cleared. Ask me about the weather.</div>';
    });

    document.querySelectorAll(".password-toggle").forEach(btn => btn.addEventListener("click", () => {
        const input = document.getElementById(btn.dataset.target);
        input.type = input.type === "password" ? "text" : "password";
        btn.innerHTML = `<i class="bi ${input.type === "password" ? "bi-eye" : "bi-eye-slash"}"></i>`;
    }));

    async function loadEmailStatus() {
        try {
            const res = await api("/api/overview");
            const s = res.status;
            document.getElementById("gmailStatus").textContent = s.gmail.status || (s.gmail.configured ? "Configured" : "Not Configured");
            document.getElementById("gmailStatus").className = `status-badge ${s.gmail.configured ? "ok" : ""}`;
            document.getElementById("gmailRecipient").value = s.primary_recipient || "";
            document.getElementById("scheduleRecipient").value = s.primary_recipient || "";
        } catch (e) { result("emailResult", e.message, "error"); }
    }
    document.getElementById("gmailForm").addEventListener("submit", async e => {
        e.preventEvent?.();
        e.preventDefault();
        const sender = document.getElementById("gmailSender").value.trim();
        const appPassword = document.getElementById("gmailPassword").value.trim();
        const recipient = document.getElementById("gmailRecipient").value.trim();
        try {
            const res = await api("/api/config/gmail/save",{method:"POST",body:JSON.stringify({sender_email:sender,app_password:appPassword,recipient_email:recipient})});
            document.getElementById("gmailPassword").value = "";
            result("emailResult",res.message,"success");
            loadEmailStatus();
        } catch (e) { result("emailResult",e.message,"error"); }
    });
    document.getElementById("btnTestGmail").addEventListener("click", async () => {
        try {
            const res = await api("/api/config/gmail/test",{method:"POST",body:JSON.stringify({send_test_email:false})});
            result("emailResult",res.message,res.success?"success":"error");
        } catch (e) { result("emailResult",e.message,"error"); }
    });
    document.getElementById("btnSendTestEmail").addEventListener("click", async () => {
        try {
            const res = await api("/api/config/gmail/test",{method:"POST",body:JSON.stringify({send_test_email:true,recipient_email:document.getElementById("gmailRecipient").value.trim()})});
            result("emailResult",res.message,res.success?"success":"error");
        } catch (e) { result("emailResult",e.message,"error"); }
    });
    document.getElementById("btnSendDailyReport").addEventListener("click", async () => {
        try {
            const res = await api("/api/email/send-now",{method:"POST",body:JSON.stringify({recipient_email:document.getElementById("gmailRecipient").value.trim(),report_type:"Full Weather and AI Advisor Report"})});
            result("emailResult",res.message||"Report sent.","success");
        } catch (e) { result("emailResult",e.message,"error"); }
    });

    async function loadSchedule() {
        try {
            const res = await api("/api/scheduler/jobs");
            const jobs = res.jobs || [];
            const active = jobs.find(j => j.status === "ACTIVE") || jobs[0];
            if (active) {
                scheduleJobId = active.job_id;
                document.getElementById("scheduleTime").value = (active.start_time || "09:00").slice(0,5);
                document.getElementById("scheduleRecipient").value = active.recipient_email || "";
                document.getElementById("scheduleEnabled").checked = active.status === "ACTIVE";
                document.getElementById("schedulerStatus").textContent = active.status;
                document.getElementById("nextScheduled").textContent = active.next_execution || "--";
            }
        } catch (e) { result("scheduleResult",e.message,"error"); }
    }
    document.getElementById("btnSaveSchedule").addEventListener("click", async () => {
        const recipient = document.getElementById("scheduleRecipient").value.trim();
        const time = document.getElementById("scheduleTime").value;
        if (!recipient || !time) return result("scheduleResult","Configure an authorized recipient and time.","error");
        const loc = currentLocation;
        const payload = {name:"Daily Weather Report",location_name:loc?.display_name || "Coimbatore, India",
            latitude:loc?.latitude || 11.0168,longitude:loc?.longitude || 76.9558,recipient_email:recipient,
            start_date:new Date().toISOString().slice(0,10),start_time:time,timezone:"Asia/Kolkata",
            schedule_type:"Daily",report_type:"Full Weather and AI Advisor Report"};
        try {
            const res = scheduleJobId ? await api(`/api/scheduler/jobs/${scheduleJobId}`,{method:"PUT",body:JSON.stringify(payload)})
                : await api("/api/scheduler/jobs",{method:"POST",body:JSON.stringify(payload)});
            scheduleJobId = res.job.job_id;
            if (!document.getElementById("scheduleEnabled").checked) {
                await api(`/api/scheduler/jobs/${scheduleJobId}/stop`,{method:"POST"});
            }
            result("scheduleResult",res.message,"success");
            loadSchedule();
        } catch (e) { result("scheduleResult",e.message,"error"); }
    });
    async function scheduleAction(action) {
        if (!scheduleJobId) return result("scheduleResult","Save a schedule first.","error");
        try {
            const res = await api(`/api/scheduler/jobs/${scheduleJobId}/${action}`,{method:"POST"});
            result("scheduleResult",res.message,"success"); loadSchedule();
        } catch (e) { result("scheduleResult",e.message,"error"); }
    }
    document.getElementById("btnPauseSchedule").addEventListener("click",()=>scheduleAction("pause"));
    document.getElementById("btnResumeSchedule").addEventListener("click",()=>scheduleAction("resume"));
    document.getElementById("btnStopSchedule").addEventListener("click",()=>scheduleAction("stop"));

    initialiseDashboard();
    setInterval(() => {
        if (currentLocation) fetchWeather(currentLocation.latitude,currentLocation.longitude,false);
    }, 10 * 60 * 1000);
})();
