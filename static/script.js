let currentThreadId = localStorage.getItem("jobmate_thread_id") || null;
let latestAnswerMarkdown = "";
let waitingForApproval = false;

function setPrompt(text) {
  document.getElementById("userInput").value = text;
}

async function uploadResume() {
  const fileInput = document.getElementById("resumeFile");
  const status = document.getElementById("resumeUploadStatus");
  const resumeText = document.getElementById("resumeText");
  const file = fileInput.files[0];

  if (!file) {
    return;
  }
  if (file.size > 5 * 1024 * 1024) {
    status.textContent = "File is too large. Maximum size is 5 MB.";
    fileInput.value = "";
    return;
  }

  status.textContent = "Reading resume...";
  resumeText.value = "";
  const formData = new FormData();
  formData.append("file", file);

  try {
    const response = await fetch("/api/resume/extract", {
      method: "POST",
      body: formData
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Could not read this resume.");
    }
    resumeText.value = data.resume_text;
    status.textContent = `Loaded ${data.filename}`;
  } catch (error) {
    status.textContent = "Resume upload failed.";
    showError(error.message);
    fileInput.value = "";
  }
}

function setLoading(isLoading, mode = "draft") {
  const sendBtn = document.getElementById("sendBtn");
  const btnText = document.getElementById("btnText");
  const btnLoader = document.getElementById("btnLoader");
  const approveBtn = document.getElementById("approveBtn");
  const reviseBtn = document.getElementById("reviseBtn");

  sendBtn.disabled = isLoading;
  approveBtn.disabled = isLoading;
  reviseBtn.disabled = isLoading;

  if (isLoading && mode === "draft") {
    btnText.classList.add("hidden");
    btnLoader.classList.remove("hidden");
  } else {
    btnText.classList.remove("hidden");
    btnLoader.classList.add("hidden");
  }
}

function showError(message) {
  const errorBox = document.getElementById("errorBox");
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
  errorBox.scrollIntoView({ behavior: "smooth", block: "center" });
}

function hideError() {
  const errorBox = document.getElementById("errorBox");
  errorBox.classList.add("hidden");
  errorBox.textContent = "";
}

function renderMarkdown(element, markdown) {
  if (typeof marked !== "undefined") {
    element.innerHTML = marked.parse(markdown || "");
  } else {
    element.innerText = markdown || "";
  }
}

function showJobListings(jobs, searchRequested) {
  const section = document.getElementById("jobListingsSection");
  const count = document.getElementById("jobListingsCount");
  const container = document.getElementById("jobListings");
  container.replaceChildren();

  if (!searchRequested) {
    section.classList.add("hidden");
    return;
  }

  const listings = Array.isArray(jobs) ? jobs : [];
  count.textContent = `${listings.length} found`;

  if (!listings.length) {
    const emptyState = document.createElement("p");
    emptyState.className = "job-listings-empty";
    emptyState.textContent = "No matching job postings were returned for this search.";
    container.appendChild(emptyState);
    section.classList.remove("hidden");
    return;
  }

  listings.forEach((job) => {
    const card = document.createElement("article");
    card.className = "job-card";

    const title = document.createElement("h4");
    title.textContent = job.title || "Untitled role";
    card.appendChild(title);

    const company = document.createElement("p");
    company.className = "job-card-company";
    company.textContent = job.company || "Company not listed";
    card.appendChild(company);

    const details = [
      job.location,
      job.job_type,
      job.salary && job.salary !== "Not listed" ? job.salary : ""
    ].filter(Boolean);
    if (details.length) {
      const metadata = document.createElement("p");
      metadata.className = "job-card-details";
      metadata.textContent = details.join(" · ");
      card.appendChild(metadata);
    }

    if (job.description_snippet) {
      const description = document.createElement("p");
      description.className = "job-card-description";
      description.textContent = job.description_snippet;
      card.appendChild(description);
    }

    try {
      const jobUrl = new URL(job.url);
      if (jobUrl.protocol === "https:" || jobUrl.protocol === "http:") {
        const link = document.createElement("a");
        link.className = "job-card-link";
        link.href = jobUrl.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "View job / Apply";
        card.appendChild(link);
      }
    } catch {
      // Listings without a valid application URL remain visible without a link.
    }

    container.appendChild(card);
  });

  section.classList.remove("hidden");
}

function showResult(
  answer,
  isDraft = false,
  jobs = [],
  searchRequested = false
) {
  latestAnswerMarkdown = answer || "";

  const resultSection = document.getElementById("resultSection");
  const resultBox = document.getElementById("resultBox");
  const resultTitle = document.getElementById("resultTitle");

  renderMarkdown(resultBox, latestAnswerMarkdown);
  showJobListings(jobs, searchRequested);
  resultTitle.textContent = isDraft ? "Draft Job Application" : "Your Job Application";
  resultSection.classList.remove("hidden");

  resultSection.scrollIntoView({
    behavior: "smooth",
    block: "start"
  });
}

function showApproval(data) {
  waitingForApproval = true;
  const section = document.getElementById("approvalSection");
  const approvalRequest = document.getElementById("approvalRequest");
  approvalRequest.textContent = data.approval_request ||
    "Review the draft, then finalize it or request changes.";
  section.classList.remove("hidden");
}

function hideApproval() {
  waitingForApproval = false;
  document.getElementById("approvalSection").classList.add("hidden");
  document.getElementById("approvalFeedback").value = "";
}

async function sendMessage() {
  hideError();

  if (waitingForApproval) {
    showError("Please finalize or revise the current draft before starting a new request.");
    return;
  }

  const input = document.getElementById("userInput");
  const message = input.value.trim();

  if (!message) {
    showError("Please describe the role or application help you need.");
    return;
  }

  setLoading(true, "draft");

  try {
    const response = await fetch("/api/apply", {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        message: message,
        resume_text: document.getElementById("resumeText").value.trim(),
        job_description: document.getElementById("jobDescription").value.trim(),
        thread_id: currentThreadId
      })
    });

    const data = await response.json();

    if (!response.ok || !data.success) {
      throw new Error(data.error || "Something went wrong.");
    }

    currentThreadId = data.thread_id;
    localStorage.setItem("jobmate_thread_id", currentThreadId);

    const jobs = data.job_listings || [];
    const searchRequested = (data.selected_agents || []).includes("job_search_agent");

    if (data.requires_approval) {
      showResult(data.answer, true, jobs, searchRequested);
      showApproval(data);
    } else {
      hideApproval();
      showResult(data.answer, false, jobs, searchRequested);
    }
  } catch (error) {
    showError(error.message);
  } finally {
    setLoading(false, "draft");
  }
}

async function submitApproval(approved) {
  hideError();

  if (!currentThreadId || !waitingForApproval) {
    showError("There is no draft waiting for approval.");
    return;
  }

  const feedbackInput = document.getElementById("approvalFeedback");
  const feedback = feedbackInput.value.trim();

  if (!approved && !feedback) {
    showError("Please enter revision feedback before requesting changes.");
    feedbackInput.focus();
    return;
  }

  setLoading(true, "approval");

  try {
    const response = await fetch("/api/apply/approve", {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        thread_id: currentThreadId,
        approved: approved,
        feedback: feedback
      })
    });

    const data = await response.json();

    if (!response.ok || !data.success) {
      throw new Error(data.error || "Could not resume the application workflow.");
    }

    hideApproval();
    const jobs = data.job_listings || [];
    const searchRequested = (data.selected_agents || []).includes("job_search_agent");
    showResult(data.answer, false, jobs, searchRequested);
  } catch (error) {
    showError(error.message);
  } finally {
    setLoading(false, "approval");
  }
}

function copyResult() {
  const resultBox = document.getElementById("resultBox");
  const text = resultBox.innerText;

  if (!text) {
    return;
  }

  navigator.clipboard.writeText(text)
    .then(() => {
      const copyBtn = document.querySelector(".copy-btn");
      const oldText = copyBtn.textContent;
      copyBtn.textContent = "Copied!";

      setTimeout(() => {
        copyBtn.textContent = oldText;
      }, 1400);
    })
    .catch(() => {
      showError("Could not copy result.");
    });
}

function downloadPDF() {
  const pdfContent = document.getElementById("pdfContent");

  if (!latestAnswerMarkdown || !pdfContent) {
    showError("No job application available to download.");
    return;
  }

  const downloadBtn = document.querySelector(".download-btn");
  const oldText = downloadBtn.textContent;
  downloadBtn.textContent = "Preparing PDF...";
  downloadBtn.disabled = true;

  const options = {
    margin: 0.5,
    filename: "job-application.pdf",
    image: {
      type: "jpeg",
      quality: 0.98
    },
    html2canvas: {
      scale: 2,
      useCORS: true,
      backgroundColor: "#ffffff"
    },
    jsPDF: {
      unit: "in",
      format: "a4",
      orientation: "portrait"
    },
    pagebreak: {
      mode: ["avoid-all", "css", "legacy"]
    }
  };

  html2pdf()
    .set(options)
    .from(pdfContent)
    .save()
    .then(() => {
      downloadBtn.textContent = oldText;
      downloadBtn.disabled = false;
    })
    .catch(() => {
      downloadBtn.textContent = oldText;
      downloadBtn.disabled = false;
      showError("Could not download PDF.");
    });
}

document.addEventListener("keydown", function (event) {
  if (event.ctrlKey && event.key === "Enter") {
    sendMessage();
  }
});
