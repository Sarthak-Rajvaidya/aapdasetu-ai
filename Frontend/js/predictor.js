
/* ============================================================
   AAPDASETU AI — DISASTER RISK PREDICTOR
   File: Frontend/js/predictor.js

   API:
   POST /api/predict

   Current ML model features:
   - rainfall
   - temperature
   - humidity

   Rainfall duration:
   - Collected as contextual information.
   - Not currently used as an ML model feature.

   Important:
   - Binary environmental-risk classification only.
   - No disaster-specific prediction.
   - No uncalibrated confidence percentages.
   ============================================================ */

"use strict";


/* ============================================================
   1. APPLICATION STATE
   ============================================================ */

let _lastPrediction = null;
let _isPredicting = false;
let _originalButtonMarkup = null;


/* ============================================================
   2. DOM REFERENCES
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
  resultHumidity: document.getElementById("resultHumidity"),

  assessmentTime: document.getElementById("resAssessmentTime")
};


/* ============================================================
   3. CONFIGURATION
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
   4. INITIALIZATION
   ============================================================ */

document.addEventListener("DOMContentLoaded", initializePredictor);


function initializePredictor() {
  const elements = [
    predictorElements.form,
    predictorElements.rainfall,
    predictorElements.rainfallDuration,
    predictorElements.temperature,
    predictorElements.humidity,
    predictorElements.button
  ];

  if (elements.some(element => !element)) {
    console.error(
      "[AapdaSetu Predictor] Required HTML elements are missing."
    );
    return;
  }

  // Preserve the original button design.
  _originalButtonMarkup = predictorElements.button.innerHTML;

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
   5. INPUT COLLECTION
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


function getSelectedDurationLabel() {
  const select = predictorElements.rainfallDuration;

  if (!select) return "Not specified";

  const selectedOption =
    select.options[select.selectedIndex];

  if (selectedOption && selectedOption.textContent.trim()) {
    return selectedOption.textContent.trim();
  }

  const value = select.value;

  return value
    ? `Last ${value} hours`
    : "Not specified";
}


/* ============================================================
   6. NUMERIC VALIDATION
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
      message: `Enter a valid ${config.label.toLowerCase()} value.`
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
   7. RAINFALL DURATION VALIDATION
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
   8. FORM VALIDATION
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

  const durationResult =
    validateRainfallDuration(values.rainfallDuration);

  const durationElement =
    predictorElements.rainfallDuration;

  if (!durationResult.valid) {
    isValid = false;

    durationElement.setCustomValidity(
      durationResult.message
    );

    durationElement.classList.add("is-invalid");

    if (!firstInvalidField) {
      firstInvalidField = durationElement;
    }
  } else {
    durationElement.setCustomValidity("");
    durationElement.classList.remove("is-invalid");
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
   9. INPUT CHANGE HANDLER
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
   10. PREDICTION SUBMISSION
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
   * Only three features are currently accepted
   * by the backend prediction schema.
   *
   * Do not send rainfall_duration_hours yet.
   */

  const payload = {
    rainfall: rainfall.value,
    temperature: temperature.value,
    humidity: humidity.value
  };

  /*
   * Keep the measurement duration for display only.
   * It is not used by the current ML model.
   */

  const displayInputs = {
    rainfall: rainfall.value,

    rainfallDuration: rainfallDuration.value,

    rainfallDurationLabel: getSelectedDurationLabel(),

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
      result,
      inputs: displayInputs,
      timestamp: new Date()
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
   11. API RESPONSE VALIDATION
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

  if (![0, 1].includes(Number(result.prediction_label))) {
    throw new Error(
      "The model returned an invalid binary prediction label."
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
    result.parameter_analysis !== undefined &&
    !Array.isArray(result.parameter_analysis)
  ) {
    throw new Error(
      "The model returned invalid parameter analysis."
    );
  }

  if (
    result.rainfall_reference !== undefined &&
    !Array.isArray(result.rainfall_reference)
  ) {
    throw new Error(
      "The model returned invalid rainfall reference information."
    );
  }
}


/* ============================================================
   12. MAIN RESULT RENDERING
   ============================================================ */

function renderPrediction(result, inputs) {
  renderBasicResult(result);

  renderConfidence(result);

  renderRecommendedSteps(result.recommended_steps);

  renderInputSummary(inputs);

  renderParameterAnalysis(
    result.parameter_analysis,
    inputs
  );

  renderAssessmentTimestamp();

  showResultPanel();
}


/* ============================================================
   13. CLASSIFICATION LABEL
   ============================================================ */

function getSafeAssessmentLabel(result) {
  const label = Number(result.prediction_label);

  if (label === 0) {
    return "No Elevated-Risk Pattern Identified";
  }

  if (label === 1) {
    return "Elevated-Risk Pattern Identified";
  }

  return "Model Assessment Unavailable";
}


function renderBasicResult(result) {
  const label = getSafeAssessmentLabel(result);

  if (predictorElements.disasterType) {
    predictorElements.disasterType.textContent = label;

    predictorElements.disasterType.dataset.prediction =
      String(result.prediction_label);
  }

  if (predictorElements.interpretation) {
    predictorElements.interpretation.textContent =
      result.risk_interpretation;
  }
}


/* ============================================================
   14. MODEL CONFIDENCE
   ============================================================ */

/*
 * A numerical predict_proba output is not automatically
 * a calibrated real-world probability.
 *
 * Display a percentage only if the backend explicitly
 * confirms that the probability is calibrated.
 */

function renderConfidence(result) {
  const block = predictorElements.confidenceBlock;
  const value = predictorElements.confidence;

  if (!block || !value) return;

  const calibrated =
    result.confidence_calibrated === true;

  const confidence = Number(result.model_confidence);

  if (
    !calibrated ||
    result.model_confidence === null ||
    result.model_confidence === undefined ||
    !Number.isFinite(confidence) ||
    confidence < 0 ||
    confidence > 1
  ) {
    block.style.display = "";

    value.textContent =
      "Unavailable — calibration pending";

    return;
  }

  block.style.display = "";

  value.textContent =
    `${(confidence * 100).toFixed(1)}%`;
}


/* ============================================================
   15. RECOMMENDED PREPAREDNESS STEPS
   ============================================================ */

function renderRecommendedSteps(steps) {
  const list = predictorElements.recommendedSteps;

  if (!list) return;

  list.replaceChildren();

  if (!Array.isArray(steps) || steps.length === 0) {
    const item = document.createElement("li");

    item.textContent =
      "Continue monitoring official weather and disaster-management advisories.";

    list.appendChild(item);

    return;
  }

  steps.forEach(step => {
    if (typeof step !== "string") return;

    const item = document.createElement("li");

    item.textContent = step;

    list.appendChild(item);
  });
}


/* ============================================================
   16. PARAMETER ANALYSIS
   ============================================================ */

function renderParameterAnalysis(analysis, inputs) {
  const container = predictorElements.parameterAnalysis;

  if (!container) {
    console.warn(
      "[AapdaSetu Predictor] Parameter analysis container not found."
    );
    return;
  }

  container.replaceChildren();

  if (!Array.isArray(analysis) || analysis.length === 0) {
    const message = document.createElement("p");

    message.className = "field-helper";

    message.textContent =
      "Parameter-level analysis is not available in this response.";

    container.appendChild(message);

  } else {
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
        String(
          parameter.parameter ||
          "Environmental parameter"
        );

      const status = document.createElement("span");

      status.className = "parameter-analysis-status";

      status.textContent =
        String(parameter.status || "Informational");

      heading.append(name, status);

      const value = document.createElement("div");

      value.className = "parameter-analysis-value";

      if (
        parameter.value !== undefined &&
        parameter.value !== null
      ) {
        const unit = parameter.unit
          ? ` ${parameter.unit}`
          : "";

        value.textContent =
          `${formatNumber(parameter.value)}${unit}`;

      } else {
        value.textContent = "Value unavailable";
      }

      const explanation = document.createElement("p");

      explanation.className =
        "parameter-analysis-description";

      explanation.textContent =
        String(
          parameter.interpretation ||
          "No additional interpretation is available."
        );

      card.append(
        heading,
        value,
        explanation
      );

      container.appendChild(card);
    });
  }

  // Add rainfall duration as contextual information.
  // It is not a feature used by the current model.

  renderDurationContext(container, inputs);
}


/* ============================================================
   17. RAINFALL DURATION CONTEXT
   ============================================================ */

function renderDurationContext(container, inputs) {
  if (!container || !inputs) return;

  const note = document.createElement("div");

  note.className = "parameter-analysis-note";

  const heading = document.createElement("strong");

  heading.textContent = "Rainfall measurement period";

  const description = document.createElement("p");

  description.textContent =
    `${inputs.rainfallDurationLabel}. ` +
    "This is contextual information collected by the frontend. " +
    "The current machine-learning model does not use rainfall duration " +
    "as a prediction feature.";

  note.append(heading, description);

  container.appendChild(note);
}


/* ============================================================
   18. ENVIRONMENTAL INPUT SUMMARY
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
      inputs.rainfallDurationLabel;
  }
}


/* ============================================================
   19. ASSESSMENT TIMESTAMP
   ============================================================ */

function renderAssessmentTimestamp() {
  const element = predictorElements.assessmentTime;

  if (!element) return;

  const timestamp = new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short"
  }).format(new Date());

  element.textContent = `Assessed on ${timestamp}`;
}


/* ============================================================
   20. NUMBER FORMATTING
   ============================================================ */

function formatNumber(value) {
  const numericValue = Number(value);

  if (!Number.isFinite(numericValue)) {
    return "—";
  }

  return new Intl.NumberFormat("en-IN", {
    maximumFractionDigits: 2
  }).format(numericValue);
}


/* ============================================================
   21. RESULT PANEL VISIBILITY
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

  panel.setAttribute("aria-atomic", "false");
}


/* ============================================================
   22. LOADING STATE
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

    if (_originalButtonMarkup !== null) {
      button.innerHTML = _originalButtonMarkup;
    }
  }
}


/* ============================================================
   23. NOTIFICATIONS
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
   24. ERROR HANDLING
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
   25. AI ASSISTANT INTEGRATION
   ============================================================ */

function handleAskAI() {
  let question;

  if (_lastPrediction) {
    const inputs = _lastPrediction.inputs;

    const result = _lastPrediction.result;

    question =
      `My AapdaSetu AI educational environmental assessment ` +
      `returned ${getSafeAssessmentLabel(result)}. ` +

      `My input conditions were: ` +
      `rainfall ${inputs.rainfall} mm, ` +
      `measurement period ${inputs.rainfallDurationLabel}, ` +
      `temperature ${inputs.temperature} degrees Celsius, ` +
      `and humidity ${inputs.humidity} percent. ` +

      `Please explain the environmental assessment, ` +
      `general preparedness measures and relevant safety precautions. ` +

      `Remember that rainfall duration is contextual information ` +
      `and is not currently used by the prediction model. ` +

      `Do not treat the model output as an official warning ` +
      `or guarantee of safety.`;

  } else {
    question =
      "How can I prepare for different environmental and disaster risks? " +
      "Please explain general preparedness and safety measures.";
  }

  const url = new URL(
    "ai-assistant.html",
    window.location.href
  );

  url.searchParams.set("ask", question);

  window.location.assign(url.toString());
}


/* ============================================================
   26. DEBUGGING SUPPORT
   ============================================================ */

function getLastPrediction() {
  return _lastPrediction;
}
