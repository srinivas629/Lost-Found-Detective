(function () {
  var prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!prefersReduced) {
    document.documentElement.classList.add("js-enabled");
  }

  var heroLines = document.querySelectorAll(".hero-line");
  if (prefersReduced) {
    heroLines.forEach(function (el) {
      el.classList.add("is-visible");
    });
  } else {
    requestAnimationFrame(function () {
      heroLines.forEach(function (el, idx) {
        setTimeout(function () {
          el.classList.add("is-visible");
        }, 120 + idx * 90);
      });
    });
  }

  // Case File Navigation active highlight
  var tabs = document.querySelectorAll(".case-tab");
  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      tabs.forEach(function (t) {
        t.classList.remove("is-active");
      });
      tab.classList.add("is-active");
    });
  });

  // Progressive scroll reveals
  var caseRows = document.querySelectorAll(".case-row");
  var agentTiles = document.querySelectorAll(".agent-tile");
  var stackTiles = document.querySelectorAll(".stack-tile");
  var chatSteps = document.querySelectorAll("[data-chat-step]");
  var chatPlayed = false;

  function playVerifyChat() {
    if (chatPlayed) return;
    chatPlayed = true;
    if (prefersReduced) {
      chatSteps.forEach(function (el) {
        el.classList.add("is-shown");
      });
      return;
    }
    var b1 = document.querySelector('[data-chat-step="1"]');
    var b2 = document.querySelector('[data-chat-step="2"]');
    var b3 = document.querySelector('[data-chat-step="3"]');
    if (b1) b1.classList.add("is-shown");
    setTimeout(function () {
      if (b2) b2.classList.add("is-shown");
    }, 380);
    setTimeout(function () {
      if (b3) b3.classList.add("is-shown");
    }, 680);
  }

  if (prefersReduced || !("IntersectionObserver" in window)) {
    caseRows.forEach(function (r) {
      r.classList.add("is-revealed");
    });
    agentTiles.forEach(function (t) {
      t.classList.add("is-revealed");
    });
    stackTiles.forEach(function (t) {
      t.classList.add("is-revealed");
    });
    playVerifyChat();
    return;
  }

  var rowObserver = new IntersectionObserver(
    function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-revealed");
          if (entry.target.id === "verify") {
            playVerifyChat();
          }
          rowObserver.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.15 }
  );

  caseRows.forEach(function (row) {
    rowObserver.observe(row);
  });

  var agentsGrid = document.querySelector(".agents-grid");
  if (agentsGrid) {
    var agentsObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            agentTiles.forEach(function (tile, idx) {
              setTimeout(function () {
                tile.classList.add("is-revealed");
              }, idx * 70);
            });
            agentsObserver.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 }
    );
    agentsObserver.observe(agentsGrid);
  }

  var stackGrid = document.querySelector(".stack-grid");
  if (stackGrid) {
    var stackObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            stackTiles.forEach(function (tile, idx) {
              setTimeout(function () {
                tile.classList.add("is-revealed");
              }, idx * 50);
            });
            stackObserver.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 }
    );
    stackObserver.observe(stackGrid);
  }
})();

