
/* ============================================================
   AAPDASETU AI — DISASTER RISK PREDICTOR
   File: Frontend/js/predictor.js

   API:
   POST /api/predict

   Expected response:
   {
     disaster_type: string,
     risk_interpretation: string,
     model_confidence: number | null,
     recommended_steps: string[]
   }

   Existing authentication and API integration are preserved.
   ============================================================ */

"use strict";

/* ============================================================
   STATE
   ============================================================ */

let _lastDisasterType = null;
let _lastPrediction = null;
let _isPredicting = false;


/* ============================================================
   DOM REFERENCES
   ============================================================ */

const predictorElements = {
  form: document.getElementById("predictForm"),

  rainfall: document.getElementById("rainfall"),
  temperature: document.getElementById("temperature"),
  humidity: document.getElementById("humidity"),

  button: document.getElementById("predictBtn"),

  placeholder: document.getElementById("predictPlaceholder"),
  result: document.getElementById("predictResult"),

  disasterType: document.getElementById("resDisasterType"),
  interpretation: document.getElementById("resInterpretation"),

  confidenceBlock: document.getElementById("confidenceBlock"),
  confidence: document.getElementById("resConfidence"),

  recommendedSteps: document.getElementById("resSteps"),

  askAiButton: document.getElementById("askAiBtn"),

  resultRainfall: document.getElementById("resultRainfall"),
  resultTemperature: document.getElementById("resultTemperature"),
  resultHumidity: document.getElementById("resultHumidity")
};


/* ============================================================
   CONFIGURATION
   ============================================================ */

const PREDICTOR_CONFIG = {
  rainfall: {
    min: 0,
    max: 1000,
    label: "Rainfall",
    unit: "mm"
  },

  temperature: {
    min: -50,
    max: 65,
    label: "Temperature",
    unit: "°C"
  },

  humidity: {
    min: 0,
    max: 100,
    label: "Humidity",
    unit: "%"
  }
};


/* ============================================================
   INITIALIZATION
   ============================================================ */

document.addEventListener("DOMContentLoaded", initializePredictor);

function initializePredictor() {
  if (!predictorElements.form) {
    console.error(
      "[AapdaSetu Predictor] Prediction form was not found."
    );
    return;
  }

  if (
    !predictorElements.rainfall ||
    !predictorElements.temperature ||
    !predictorElements.humidity ||
    !predictorElements.button
  ) {
    console.error(
      "[AapdaSetu Predictor] One or more required form elements are missing."
    );
    return;
  }

  predictorElements.form.addEventListener(
    "submit",
    handlePrediction
  );

  predictorElements.form.addEventListener(
    "input",
    handleInputChange
  );

  if (predictorElements.askAiButton) {
    predictorElements.askAiButton.addEventListener(
      "click",
      handleAskAI
    );
  }

  console.info(
    "[AapdaSetu Predictor] Initialized successfully."
  );
}


/* ============================================================
   INPUT VALIDATION
   ============================================================ */

function getInputValues() {
  return {
    rainfall: predictorElements.rainfall.value.trim(),
    temperature: predictorElements.temperature.value.trim(),
    humidity: predictorElements.humidity.value.trim()
  };
}


function validateInput(field, rawValue) {
  const config = PREDICTOR_CONFIG[field];

  if (!config) {
    return {
      valid: false,
      message: "Invalid input field."
    };
  }

  if (rawValue === "") {
    return {
      valid: false,
      message: `${config.label} is required.`
    };
  }

  const value = Number(rawValue);

  if (!Number.isFinite(value)) {
    return {
      valid: false,
      message: `Enter a valid ${config.label.toLowerCase()} value.`
    };
  }

  if (value < config.min || value > config.max) {
    return {
      valid: false,
      message:
        `${config.label} must be between ${config.min} and ${config.max} ${config.unit}.`
    };
  }

  return {
    valid: true,
    value
  };
}


function validateForm() {
  const values = getInputValues();

  const fields = [
    ["rainfall", predictorElements.rainfall],
    ["temperature", predictorElements.temperature],
    ["humidity", predictorElements.humidity]
  ];

  let isValid = true;
  let firstInvalidField = null;

  fields.forEach(([field, element]) => {
    const result = validateInput(field, values[field]);

    if (!result.valid) {
      isValid = false;

      element.setCustomValidity(result.message);
      element.classList.add("is-invalid");

      if (!firstInvalidField) {
        firstInvalidField = element;
      }
    } else {
      element.setCustomValidity("");
      element.classList.remove("is-invalid");
    }
  });

  if (!isValid) {
    if (firstInvalidField) {
      firstInvalidField.reportValidity();
      firstInvalidField.focus();
    }

    showNotification(
      "Please correct the highlighted input fields.",
      "error"
    );
  }

  return isValid;
}


function handleInputChange(event) {
  const element = event.target;

  if (!element || !element.id) return;

  if (
    element.id === "rainfall" ||
    element.id === "temperature" ||
    element.id === "humidity"
  ) {
    element.setCustomValidity("");
    element.classList.remove("is-invalid");
  }
}


/* ============================================================
   PREDICTION SUBMISSION
   ============================================================ */

async function handlePrediction(event) {
  event.preventDefault();

  if (_isPredicting) return;

  if (!validateForm()) return;

  const values = getInputValues();

  const rainfall = validateInput("rainfall", values.rainfall);
  const temperature = validateInput("temperature", values.temperature);
  const humidity = validateInput("humidity", values.humidity);

  if (!rainfall.valid || !temperature.valid || !humidity.valid) {
    return;
  }

  const payload = {
    rainfall: rainfall.value,
    temperature: temperature.value,
    humidity: humidity.value
  };

  setLoadingState(true);

  try {
    if (typeof apiFetch !== "function") {
      throw new Error(
        "API service is unavailable. Please reload the application."
      );
    }

    const result = await apiFetch(
      "/api/predict",
      {
        method: "POST",
        body: payload
      }
    );

    validatePredictionResponse(result);

    renderPrediction(result, payload);

    _lastDisasterType = result.disaster_type;
    _lastPrediction = {
      disasterType: result.disaster_type,
      inputs: payload
    };

    showNotification(
      "Risk assessment completed successfully.",
      "success"
    );

  } catch (error) {
    console.error(
      "[AapdaSetu Predictor] Prediction error:",
      error
    );

    showNotification(
      getErrorMessage(error),
      "error"
    );

  } finally {
    setLoadingState(false);
  }
}


/* ============================================================
   RESPONSE VALIDATION
   ============================================================ */

function validatePredictionResponse(result) {
  if (
    !result ||
    typeof result !== "object" ||
    Array.isArray(result)
  ) {
    throw new Error(
      "The prediction service returned an invalid response."
    );
  }

  if (
    typeof result.disaster_type !== "string" ||
    !result.disaster_type.trim()
  ) {
    throw new Error(
      "The model response is missing the disaster classification."
    );
  }

  if (
    typeof result.risk_interpretation !== "string" ||
    !result.risk_interpretation.trim()
  ) {
    throw new Error(
      "The model response is missing the risk interpretation."
    );
  }

  if (
    !Array.isArray(result.recommended_steps) ||
    !result.recommended_steps.every(
      step => typeof step === "string"
    )
  ) {
    throw new Error(
      "The model returned invalid preparedness recommendations."
    );
  }

  if (result.model_confidence !== null &&
      result.model_confidence !== undefined) {

    const confidence = Number(result.model_confidence);

    if (
      !Number.isFinite(confidence) ||
      confidence < 0 ||
      confidence > 1
    ) {
      throw new Error(
        "The model returned an invalid confidence value."
      );
    }
  }
}


/* ============================================================
   RENDER PREDICTION
   ============================================================ */

function renderPrediction(result, inputs) {
  renderBasicResult(result);

  renderConfidence(result.model_confidence);

  renderRecommendedSteps(result.recommended_steps);

  renderInputSummary(inputs);

  showResultPanel();
}


function renderBasicResult(result) {
  if (predictorElements.disasterType) {
    predictorElements.disasterType.textContent =
      result.disaster_type;
  }

  if (predictorElements.interpretation) {
    predictorElements.interpretation.textContent =
      result.risk_interpretation;
  }
}


/* ============================================================
   CONFIDENCE DISPLAY
   ============================================================ */

function renderConfidence(confidence) {
  const block = predictorElements.confidenceBlock;
  const value = predictorElements.confidence;

  if (!block || !value) return;

  if (
    confidence === null ||
    confidence === undefined
  ) {
    block.style.display = "none";
    value.textContent = "—";
    return;
  }

  const numericConfidence = Number(confidence);

  if (
    !Number.isFinite(numericConfidence) ||
    numericConfidence < 0 ||
    numericConfidence > 1
  ) {
    block.style.display = "none";
    value.textContent = "—";
    return;
  }

  block.style.display = "";

  value.textContent =
    `${Math.round(numericConfidence * 100)}%`;
}


/* ============================================================
   PREPAREDNESS RECOMMENDATIONS
   ============================================================ */

function renderRecommendedSteps(steps) {
  const list = predictorElements.recommendedSteps;

  if (!list) return;

  list.replaceChildren();

  if (!steps.length) {
    const item = document.createElement("li");

    item.textContent =
      "No specific preparedness steps were provided by the model.";

    list.appendChild(item);
    return;
  }

  steps.forEach(step => {
    const item = document.createElement("li");

    // textContent prevents HTML/script injection from API data.
    item.textContent = step;

    list.appendChild(item);
  });
}


/* ============================================================
   ENVIRONMENTAL INPUT SUMMARY
   ============================================================ */

function renderInputSummary(inputs) {
  const summaryFields = [
    {
      element: predictorElements.resultRainfall,
      value: inputs.rainfall,
      unit: "mm"
    },
    {
      element: predictorElements.resultTemperature,
      value: inputs.temperature,
      unit: "°C"
    },
    {
      element: predictorElements.resultHumidity,
      value: inputs.humidity,
      unit: "%"
    }
  ];

  summaryFields.forEach(field => {
    if (!field.element) return;

    field.element.textContent =
      `${formatNumber(field.value)} ${field.unit}`;
  });
}


function formatNumber(value) {
  return new Intl.NumberFormat("en-IN", {
    maximumFractionDigits: 2
  }).format(value);
}


/* ============================================================
   RESULT PANEL VISIBILITY
   ============================================================ */

function showResultPanel() {
  if (predictorElements.placeholder) {
    predictorElements.placeholder.classList.add("d-none");
  }

  const panel = predictorElements.result;

  if (!panel) return;

  panel.classList.remove("d-none");

  // Restart the animation when another prediction is rendered.
  panel.classList.remove("as-fade-in");

  void panel.offsetWidth;

  panel.classList.add("as-fade-in");

  panel.setAttribute("aria-live", "polite");
}


/* ============================================================
   LOADING STATE
   ============================================================ */

function setLoadingState(isLoading) {
  _isPredicting = isLoading;

  const button = predictorElements.button;

  if (!button) return;

  if (isLoading) {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");

    button.innerHTML = `
      <span
        class="spinner-border spinner-border-sm me-2"
        role="status"
        aria-hidden="true">
      </span>
      <span>Analysing conditions...</span>
    `;

  } else {
    button.disabled = false;
    button.removeAttribute("aria-busy");

    button.innerHTML = `
      <i class="bi bi-stars"></i>
      <span>Run Risk Assessment</span>
      <i class="bi bi-arrow-right ms-auto"></i>
    `;
  }
}


/* ============================================================
   NOTIFICATIONS
   ============================================================ */

function showNotification(message, type = "info") {
  if (typeof showToast === "function") {
    showToast(message, type);
    return;
  }

  console[type === "error" ? "error" : "log"](
    `[AapdaSetu Predictor] ${message}`
  );
}


/* ============================================================
   ERROR HANDLING
   ============================================================ */

function getErrorMessage(error) {
  if (!error) {
    return "Something went wrong. Please try again.";
  }

  if (typeof error.message === "string") {
    const message = error.message.trim();

    if (
      message &&
      message.length < 300
    ) {
      return message;
    }
  }

  return "Unable to complete the prediction. Please check your connection and try again.";
}


/* ============================================================
   AI ASSISTANT INTEGRATION
   ============================================================ */

function handleAskAI() {
  let question;

  if (_lastPrediction) {
    const inputs = _lastPrediction.inputs;

    question =
      `My AapdaSetu AI educational risk assessment returned ` +
      `${_lastPrediction.disasterType}. ` +
      `The input conditions were rainfall ${inputs.rainfall} mm, ` +
      `temperature ${inputs.temperature} degrees Celsius, ` +
      `and humidity ${inputs.humidity} percent. ` +
      `Please explain general preparedness measures and ` +
      `relevant safety precautions for this assessment. ` +
      `Do not treat the model output as an official warning.`;
  } else {
    question =
      "How can I prepare for different disaster risks? " +
      "Please explain general preparedness and safety measures.";
  }

  const url = new URL(
    "ai-assistant.html",
    window.location.href
  );

  url.searchParams.set("ask", question);

  window.location.assign(url.toString());
}
