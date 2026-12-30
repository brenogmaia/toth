(function () {
    "use strict";

    function initSignaturePad() {
        const canvas = document.getElementById("signature-canvas");
        const input = document.getElementById("id_signature_data");
        const clearBtn = document.getElementById("signature-clear-btn");
        const form = document.getElementById("signature-form");
        if (!canvas || !input || !form) {
            return;
        }

        const ctx = canvas.getContext("2d");
        let drawing = false;
        let hasStrokes = false;

        function resizeCanvas() {
            const rect = canvas.getBoundingClientRect();
            if (!rect.width) return;
            const dpr = Math.max(window.devicePixelRatio || 1, 1);
            canvas.width = Math.floor(rect.width * dpr);
            canvas.height = Math.floor(rect.height * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.lineCap = "round";
            ctx.lineJoin = "round";
            ctx.lineWidth = 2.4;
            ctx.strokeStyle = "#0f172a";
        }

        resizeCanvas();

        function getPos(evt) {
            const rect = canvas.getBoundingClientRect();
            return {
                x: evt.clientX - rect.left,
                y: evt.clientY - rect.top,
            };
        }

        canvas.addEventListener("pointerdown", function (evt) {
            evt.preventDefault();
            if (canvas.setPointerCapture) {
                try {
                    canvas.setPointerCapture(evt.pointerId);
                } catch (_) {
                    // Alguns navegadores mobile rejeitam pointer capture em containers roláveis
                }
            }
            drawing = true;
            const pos = getPos(evt);
            ctx.beginPath();
            ctx.moveTo(pos.x, pos.y);
            ctx.lineTo(pos.x + 0.1, pos.y + 0.1);
            ctx.stroke();
            hasStrokes = true;
        });

        canvas.addEventListener("pointermove", function (evt) {
            if (!drawing) return;
            evt.preventDefault();
            const pos = getPos(evt);
            ctx.lineTo(pos.x, pos.y);
            ctx.stroke();
            hasStrokes = true;
        });

        function stopDrawing(evt) {
            if (!drawing) return;
            drawing = false;
            ctx.closePath();
            if (evt && canvas.hasPointerCapture) {
                try {
                    if (canvas.hasPointerCapture(evt.pointerId)) {
                        canvas.releasePointerCapture(evt.pointerId);
                    }
                } catch (_) {
                    // Ignora caso o ponteiro já tenha sido liberado
                }
            }
        }

        canvas.addEventListener("pointerup", stopDrawing);
        canvas.addEventListener("pointercancel", stopDrawing);

        if (clearBtn) {
            clearBtn.addEventListener("click", function () {
                ctx.clearRect(0, 0, canvas.width, canvas.height);
                hasStrokes = false;
                input.value = "";
            });
        }

        form.addEventListener("submit", function (evt) {
            if (!hasStrokes) {
                evt.preventDefault();
                alert("Desenhe a assinatura no quadro antes de salvar.");
                return;
            }
            input.value = canvas.toDataURL("image/png");
        });
    }

    function initGeolocation() {
        const container = document.getElementById("geo-capture-container");
        if (!container) return;

        const latInput = document.getElementById("id_latitude");
        const lonInput = document.getElementById("id_longitude");
        const accInput = document.getElementById("id_geo_accuracy_m");
        const statusEl = document.getElementById("geo-status-text");
        const btn = document.getElementById("geo-capture-btn");
        const shouldAutoCapture = container.dataset.autoCapture === "true";

        function requestGeo(isSilent) {
            if (!navigator.geolocation) {
                if (!isSilent && statusEl) {
                    statusEl.textContent = "Geolocalização não suportada neste dispositivo.";
                }
                return;
            }
            if (!isSilent && statusEl) {
                statusEl.textContent = "Obtendo localização GPS...";
            }
            navigator.geolocation.getCurrentPosition(
                function (position) {
                    const lat = position.coords.latitude.toFixed(6);
                    const lon = position.coords.longitude.toFixed(6);
                    const acc = Math.max(0, position.coords.accuracy || 0).toFixed(2);
                    if (latInput) latInput.value = lat;
                    if (lonInput) lonInput.value = lon;
                    if (accInput) accInput.value = acc;
                    if (statusEl) {
                        statusEl.textContent = "GPS capturado (" + lat + ", " + lon + " · ±" + Math.round(Number(acc)) + " m). Clique em Salvar Progresso para gravar.";
                    }
                },
                function () {
                    if (!isSilent && statusEl) {
                        statusEl.textContent = "Não foi possível obter o GPS agora. O salvamento e a conclusão continuam liberados.";
                    }
                },
                {
                    enableHighAccuracy: true,
                    timeout: 8000,
                    maximumAge: 60000,
                }
            );
        }

        if (btn) {
            btn.addEventListener("click", function () {
                requestGeo(false);
            });
        }

        if (shouldAutoCapture) {
            requestGeo(true);
        }
    }

    function initPhotoCaptionAutofill() {
        const select = document.getElementById("id_photo_item");
        const captionInput = document.getElementById("id_photo_caption");
        if (!select || !captionInput) return;

        function getSuggestedCaption() {
            const option = select.options[select.selectedIndex];
            if (!option) return "Evidência geral";
            return (option.dataset.caption || "Evidência geral").trim();
        }

        function applySuggestion() {
            const currentValue = captionInput.value.trim();
            const lastAuto = (captionInput.dataset.lastAutoCaption || "").trim();
            const isAutofilled = captionInput.dataset.autofilled === "true";

            if (currentValue === "" || (isAutofilled && currentValue === lastAuto)) {
                const suggestion = getSuggestedCaption();
                captionInput.value = suggestion;
                captionInput.dataset.lastAutoCaption = suggestion;
                captionInput.dataset.autofilled = "true";
            }
        }

        // Pré-preenche ao abrir se o campo iniciar vazio
        if (captionInput.value.trim() === "") {
            const initialSuggestion = getSuggestedCaption();
            captionInput.value = initialSuggestion;
            captionInput.dataset.lastAutoCaption = initialSuggestion;
            captionInput.dataset.autofilled = "true";
        } else {
            captionInput.dataset.autofilled = "false";
        }

        captionInput.addEventListener("input", function () {
            const currentValue = captionInput.value.trim();
            const lastAuto = (captionInput.dataset.lastAutoCaption || "").trim();
            if (currentValue !== lastAuto) {
                captionInput.dataset.autofilled = "false";
            }
        });

        select.addEventListener("change", applySuggestion);
    }

    document.addEventListener("DOMContentLoaded", function () {
        initSignaturePad();
        initGeolocation();
        initPhotoCaptionAutofill();
    });
})();
