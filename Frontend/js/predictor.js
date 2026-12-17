
/* ============================================================
   AAPDASETU AI — DISASTER RISK PREDICTOR
   File: Frontend/js/predictor.js

   API:
   POST /api/predict

   Currently supported model inputs:
   - rainfall
   - temperature
   - humidity

   Rainfall duration is collected by the frontend for context.
   It will become a model input after the backend schema and
   training pipeline are updated.

   ============================================================ */

"use strict";


/* ============================================================
   STATE
   ============================================================ */

let _lastPrediction = null;
let _isPredicting = false;


/* ============================================================
   DOM REFERENCES
   ============================================================ */

const predictorElements = {
  form: document.getElementById("predictForm"),

  rainfall: document.getElementById("rainfall"),
  rainfallDuration: document.getElementById("rainfallDuration"),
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

  parameterAnalysis: document.getElementById("resParameterAnalysis"),

  askAiButton: document.getElementById("askAiBtn"),

  resultRainfall: document.getElementById("resultRainfall"),
  resultRainfallDuration: document.getElementById("resultRainfallDuration"),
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
  },

  rainfallDuration: {
    allowedValues: ["1", "3", "6", "12", "24"],
    label: "Rainfall measurement period"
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

  const requiredElements = [
    predictorElements.rainfall,
    predictorElements.rainfallDuration,
    predictorElements.temperature,
    predictorElements.humidity,
    predictorElements.button
  ];

  if (requiredElements.some(element => !element)) {
    console.error(
      "[AapdaSetu Predictor] Required form elements are missing."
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

  predictorElements.form.addEventListener(
    "change",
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
   INPUT COLLECTION
   ============================================================ */

function getInputValues() {
  return {
    rainfall: predictorElements.rainfall.value.trim(),

    rainfallDuration:
      predictorElements.rainfallDuration.value.trim(),

    temperature: predictorElements.temperature.value.trim(),

    humidity: predictorElements.humidity.value.trim()
  };
}


/* ============================================================
   NUMERIC INPUT VALIDATION
   ============================================================ */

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
      message:
        `Enter a valid ${config.label.toLowerCase()} value.`
    };
  }

  if (value < config.min || value > config.max) {
    return {
      valid: false,
      message:
        `${config.label} must be between ` +
        `${config.min} and ${config.max} ${config.unit}.`
    };
  }

  return {
    valid: true,
    value
  };
}


/* ============================================================
   RAINFALL DURATION VALIDATION
   ============================================================ */

function validateRainfallDuration(rawValue) {
  const allowed =
    PREDICTOR_CONFIG.rainfallDuration.allowedValues;

  if (!rawValue) {
    return {
      valid: false,
      message: "Please select the rainfall measurement period."
    };
  }

  if (!allowed.includes(rawValue)) {
    return {
      valid: false,
      message: "Select a valid rainfall measurement period."
    };
  }

  return {
    valid: true,
    value: Number(rawValue)
  };
}


/* ============================================================
   FORM VALIDATION
   ============================================================ */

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


  // Validate rainfall duration.

  const durationResult =
    validateRainfallDuration(values.rainfallDuration);

  if (!durationResult.valid) {
    isValid = false;

    predictorElements.rainfallDuration.setCustomValidity(
      durationResult.message
    );

    predictorElements.rainfallDuration.classList.add(
      "is-invalid"
    );

    if (!firstInvalidField) {
      firstInvalidField =
        predictorElements.rainfallDuration;
    }

  } else {
    predictorElements.rainfallDuration.setCustomValidity("");

    predictorElements.rainfallDuration.classList.remove(
      "is-invalid"
    );
  }


  if (!isValid && firstInvalidField) {
    firstInvalidField.reportValidity();
    firstInvalidField.focus();

    showNotification(
      "Please correct the highlighted input fields.",
      "error"
    );
  }

  return isValid;
}


/* ============================================================
   INPUT CHANGE HANDLER
   ============================================================ */

function handleInputChange(event) {
  const element = event.target;

  if (!element || !element.id) return;

  const allowedIds = [
    "rainfall",
    "rainfallDuration",
    "temperature",
    "humidity"
  ];

  if (!allowedIds.includes(element.id)) return;

  element.setCustomValidity("");
  element.classList.remove("is-invalid");
}


/* ============================================================
   PREDICTION SUBMISSION
   ============================================================ */

async function handlePrediction(event) {
  event.preventDefault();

  if (_isPredicting) return;

  if (!validateForm()) return;

  const values = getInputValues();

  const rainfall =
    validateInput("rainfall", values.rainfall);

  const temperature =
    validateInput("temperature", values.temperature);

  const humidity =
    validateInput("humidity", values.humidity);

  const rainfallDuration =
    validateRainfallDuration(values.rainfallDuration);


  if (
    !rainfall.valid ||
    !temperature.valid ||
    !humidity.valid ||
    !rainfallDuration.valid
  ) {
    return;
  }


  /*
   * IMPORTANT:
   * The current backend schema accepts only these three
   * model features. Do not send rainfall_duration_hours
   * until the backend schema is updated.
   */

  const payload = {
    rainfall: rainfall.value,
    temperature: temperature.value,
    humidity: humidity.value
  };


  // Keep duration as contextual frontend information.

  const displayInputs = {
    rainfall: rainfall.value,
    rainfallDuration: rainfallDuration.value,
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

    renderPrediction(result, displayInputs);

    _lastPrediction = {
      result: result,
      inputs: displayInputs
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
      "The model response is missing its classification label."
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

  if (
    result.model_confidence !== null &&
    result.model_confidence !== undefined
  ) {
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

  if (
    result.prediction_label !== undefined &&
    ![0, 1].includes(Number(result.prediction_label))
  ) {
    throw new Error(
      "The model returned an invalid prediction label."
    );
  }

  if (
    result.parameter_analysis !== undefined &&
    !Array.isArray(result.parameter_analysis)
  ) {
    throw new Error(
      "The model returned invalid parameter analysis."
    );
  }
}


/* ============================================================
   PREDICTION RENDERING
   ============================================================ */

function renderPrediction(result, inputs) {
  renderBasicResult(result);

  renderConfidence(result.model_confidence);

  renderRecommendedSteps(result.recommended_steps);

  renderInputSummary(inputs);

  renderParameterAnalysis(result.parameter_analysis);

  showResultPanel();
}


/* ============================================================
   BASIC RESULT
   ============================================================ */

function renderBasicResult(result) {
  if (predictorElements.disasterType) {
    predictorElements.disasterType.textContent =
      getSafeAssessmentLabel(result);
  }

  if (predictorElements.interpretation) {
    predictorElements.interpretation.textContent =
      result.risk_interpretation;
  }
}


/*
 * The existing model is a binary environmental-risk classifier.
 * Avoid displaying "Normal Conditions" for class 0 because
 * it could incorrectly imply that conditions are safe.
 */

function getSafeAssessmentLabel(result) {
  const label = result.prediction_label;

  if (Number(label) === 0) {
    return "No Elevated-Risk Pattern Identified";
  }

  if (Number(label) === 1) {
    return "Elevated-Risk Pattern Identified";
  }

  const originalLabel =
    String(result.disaster_type || "").trim();

  if (originalLabel.toLowerCase() === "normal conditions") {
    return "No Elevated-Risk Pattern Identified";
  }

  return originalLabel || "Model Assessment";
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
   RECOMMENDED PREPAREDNESS STEPS
   ============================================================ */

function renderRecommendedSteps(steps) {
  const list = predictorElements.recommendedSteps;

  if (!list) return;

  list.replaceChildren();

  if (!steps.length) {
    const item = document.createElement("li");

    item.textContent =
      "Continue monitoring official weather and disaster-management advisories.";

    list.appendChild(item);
    return;
  }

  steps.forEach(step => {
    const item = document.createElement("li");

    item.textContent = step;

    list.appendChild(item);
  });
}


/* ============================================================
   PARAMETER ANALYSIS
   ============================================================ */

function renderParameterAnalysis(analysis) {
  const container = predictorElements.parameterAnalysis;

  if (!container) return;

  container.replaceChildren();

  if (!Array.isArray(analysis) || analysis.length === 0) {
    const message = document.createElement("p");

    message.className = "field-helper";

    message.textContent =
      "Parameter-level analysis is not available in this response.";

    container.appendChild(message);
    return;
  }

  analysis.forEach(parameter => {
    if (!parameter || typeof parameter !== "object") {
      return;
    }

    const card = document.createElement("article");

    card.className = "parameter-analysis-item";

    const heading = document.createElement("div");

    heading.className = "parameter-analysis-heading";

    const name = document.createElement("strong");

    name.textContent =
      String(parameter.parameter || "Environmental parameter");

    const status = document.createElement("span");

    status.className = "parameter-analysis-status";

    status.textContent =
      String(parameter.status || "Informational");

    heading.append(name, status);

    const value = document.createElement("div");

    value.className = "parameter-analysis-value";

    const rawValue = parameter.value;

    if (
      rawValue !== undefined &&
      rawValue !== null
    ) {
      const unit = parameter.unit
        ? ` ${parameter.unit}`
        : "";

      value.textContent = `${rawValue}${unit}`;
    } else {
      value.textContent = "Value unavailable";
    }

    const explanation = document.createElement("p");

    explanation.className = "parameter-analysis-description";

    explanation.textContent =
      String(
        parameter.interpretation ||
        "No additional interpretation is available."
      );

    card.append(heading, value, explanation);

    container.appendChild(card);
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


  if (predictorElements.resultRainfallDuration) {
    predictorElements.resultRainfallDuration.textContent =
      `${inputs.rainfallDuration} hour(s)`;
  }
}


/* ============================================================
   NUMBER FORMATTING
   ============================================================ */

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

    button.replaceChildren();

    const spinner = document.createElement("span");

    spinner.className =
      "spinner-border spinner-border-sm me-2";

    spinner.setAttribute("role", "status");

    spinner.setAttribute("aria-hidden", "true");

    const text = document.createElement("span");

    text.textContent = "Analysing conditions...";

    button.append(spinner, text);

  } else {
    button.disabled = false;

    button.removeAttribute("aria-busy");

    button.replaceChildren();

    const stars = document.createElement("i");

    stars.className = "bi bi-stars";

    const text = document.createElement("span");

    text.textContent = "Run Risk Assessment";

    const arrow = document.createElement("i");

    arrow.className = "bi bi-arrow-right ms-auto";

    button.append(stars, text, arrow);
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

    if (message && message.length < 300) {
      return message;
    }
  }

  return (
    "Unable to complete the prediction. " +
    "Please check your connection and try again."
  );
}


/* ============================================================
   AI ASSISTANT INTEGRATION
   ============================================================ */

function handleAskAI() {
  let question;

  if (_lastPrediction) {
    const inputs = _lastPrediction.inputs;

    const result = _lastPrediction.result;

    question =
      `My AapdaSetu AI educational risk assessment returned ` +
      `${getSafeAssessmentLabel(result)}. ` +

      `The input conditions were rainfall ${inputs.rainfall} mm ` +
      `measured over ${inputs.rainfallDuration} hours, ` +

      `temperature ${inputs.temperature} degrees Celsius, ` +
      `and humidity ${inputs.humidity} percent. ` +

      `Please explain general preparedness measures and ` +
      `relevant safety precautions. Do not treat the model ` +
      `output as an official warning.`;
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
