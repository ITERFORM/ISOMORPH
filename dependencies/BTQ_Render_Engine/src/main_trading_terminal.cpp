/**
 * BTQuant Trading Terminal - Main Entry Point
 *
 * Professional DOM trading terminal with real-time market data visualization
 * Built on BTQ_Render_Engine with Vulkan backend
 */

#include <chrono>
#include <algorithm>
#include <format>
#include <csignal>
#include <filesystem>
#include <iostream>
#include <cstdio>
#include <memory>
#include <string>
#include <thread>

// Project headers
#include "components/panel_manager.hpp"
#include "components/quant_workspace_component.hpp"
#include "components/theme_manager.hpp"
#include "hotspine_data_bridge.hpp"
#include "market_data_processor.hpp"
#include "performance/debug_overlay.hpp"
#include "performance/panel_profiler.hpp"
#include "system/system_optimizer.hpp"
#include "vulkan_dashboard_advanced.hpp"

using namespace BTQuant;
using namespace BTQuant::RenderEngine;

// ============================================================================
// Main Entry Point
// ============================================================================

int main(int argc, char** argv) {
  (void)argc;
  (void)argv;
  // Line-buffer stdout/stderr: full buffering to the log file hid the
  // real startup timeline ("died at line 14" while actually further on).
  setvbuf(stdout, nullptr, _IOLBF, 0);
  setvbuf(stderr, nullptr, _IOLBF, 0);
  // Resource-root bootstrap: every asset path in this codebase (shaders/spirv,
  // default_layout.json, settings/, watchlist_config.ini, imgui.ini) is CWD-
  // relative, so launching ./build/BTQuantTerminal from build/ failed to load
  // shaders ("Shader load failed") and the layout. Pick the first directory
  // (CWD, its parent, exe dir, its parent) that really holds the runtime
  // assets and chdir there — one fix for every relative path.
  {
    namespace fs = std::filesystem;
    std::error_code ec;
    std::vector<fs::path> cands;
    cands.push_back(fs::current_path(ec));
    cands.push_back(fs::current_path(ec).parent_path());
    const fs::path exe = fs::read_symlink("/proc/self/exe", ec);
    if (!ec) {
      cands.push_back(exe.parent_path());
      cands.push_back(exe.parent_path().parent_path());
    }
    for (const auto& dir : cands) {
      if (!dir.empty() && fs::exists(dir / "shaders" / "spirv" / "lob_heatmap.spv")) {
        fs::current_path(dir, ec);  // best effort; leave CWD on failure
        break;
      }
    }
  }
  std::cout << "========================================" << std::endl;
  std::cout << "  BTQuant Trading Terminal v1.0.0" << std::endl;
  std::cout << "========================================" << std::endl;

  // 1. Initialize MarketDataProcessor (The Data Core) - Created ABSOLUTELY FIRST to be destroyed LAST
  std::cout << "Initializing Data Layer..." << std::endl;
  auto market_processor = std::make_shared<BTQuant::RenderEngine::MarketDataProcessor>();

  // 2. System Optimization & Logger
  auto system_optimizer = std::make_unique<BTQuant::System::SystemOptimizer>();
  system_optimizer->optimize();

  // 3. Data Bridge
  // Canonical shm name — the collector (ccapi hotspine_writer) and every
  // other reader (hotspine_reader.hpp) use "/btquant_hotspine"; "/btquant"
  // was the pre-contract name and made startup fail with ENOENT.
  auto data_bridge = std::make_shared<BTQuant::HotSpineDataBridge>("/btquant_hotspine");
  data_bridge->setMarketDataProcessor(market_processor);

  if (auto res = data_bridge->start(); !res) {
    std::cerr << "✗ Failed to initialize HotSpine data bridge: " << res.error() << std::endl;
    return 1;
  }
  std::cout << "✓ Data Pipeline active" << std::endl;

  // 4. Initialize Dashboard (Vulkan + ImGui) - Creates Workspace + PanelManager + Trading Systems internally
  VulkanDashboardConfig dashboard_config;
  dashboard_config.enable_validation_layers = false;

  auto dashboard = std::make_unique<BTQuant::VulkanDashboard>(1920, 1080, data_bridge, market_processor, dashboard_config);

  if (auto res = dashboard->initialize(); !res) {
    std::cerr << "✗ Failed to initialize Vulkan dashboard: " << res.error() << std::endl;
    return 1;
  }
  std::cout << "✓ Vulkan Dashboard initialized" << std::endl;

  // 5. Configure Theme
  ThemeManager::getInstance().applyTheme(ThemeType::DarkNeon);

  // 5.1 Queue the layout: applies on the FIRST FRAME so panel geometry
  // uses the real DisplaySize (pre-loop we only knew the 1080 default vs
  // the 1033 drawable → bottom-row overhang and a dead band). The [SYM]
  // startup pick resolves inside PanelManager::render as well — frame
  // polled, non-blocking, same log line.
  if (auto* workspace = dashboard->get_workspace_component()) {
    if (auto* panel_mgr = workspace->getPanelManager()) {
      panel_mgr->clear_panels();  // deterministic start, no stale saves
      panel_mgr->queue_layout_preset(LayoutPreset::MODERN_TRADING);
      std::cout << "✓ Queued MODERN_TRADING layout preset (first-frame apply)"
                << std::endl;
    }
  }

  // 6. Setup Custom Menu Bar
  dashboard->set_custom_menubar_callback([&dashboard]() {
    if (ImGui::BeginMenu("File")) {
      auto* workspace = dashboard->get_workspace_component();
      auto* panel_mgr = workspace ? workspace->getPanelManager() : nullptr;

      if (ImGui::MenuItem("Save Layout")) {
        if (panel_mgr) panel_mgr->save_layout("default_layout.json");
      }
      if (ImGui::MenuItem("Load Layout")) {
        if (panel_mgr) panel_mgr->load_layout("default_layout.json");
      }
      ImGui::Separator();
      if (ImGui::MenuItem("Exit")) {
        std::cout << "Exit requested via menu" << std::endl;
        exit(0);
      }
      ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("View")) {
      static bool show_perf = true;
      if (ImGui::MenuItem("Performance Overlay", nullptr, &show_perf)) {
        dashboard->set_show_performance_overlay(show_perf);
      }

      if (ImGui::MenuItem("Debug Overlay (F12)")) {
        g_debug_overlay.toggle_visibility();
      }

      auto* workspace = dashboard->get_workspace_component();
      auto* panel_mgr = workspace ? workspace->getPanelManager() : nullptr;

      if (ImGui::MenuItem("Dashboard Controls")) {
        if (workspace) {
          workspace->set_show_dashboard_controls(
              !workspace->get_show_dashboard_controls());
        }
      }

      if (ImGui::MenuItem("Auto Arrange Panels")) {
        if (panel_mgr) panel_mgr->auto_arrange_panels();
      }

      ImGui::Separator();

      // Layout Presets submenu
      if (ImGui::BeginMenu("Layout Presets")) {
        if (ImGui::MenuItem("Default", "Ctrl+1")) {
          if (panel_mgr) panel_mgr->apply_layout_preset(LayoutPreset::DEFAULT);
        }
        if (ImGui::MenuItem("Modern Trading", "Ctrl+2")) {
          if (panel_mgr) panel_mgr->apply_layout_preset(LayoutPreset::MODERN_TRADING);
        }
        if (ImGui::MenuItem("Dashboard Only", "Ctrl+3")) {
          if (panel_mgr) panel_mgr->apply_layout_preset(LayoutPreset::DASHBOARD_ONLY);
        }
        if (ImGui::MenuItem("Chart Focus", "Ctrl+4")) {
          if (panel_mgr) panel_mgr->apply_layout_preset(LayoutPreset::CHART_FOCUS);
        }
        if (ImGui::MenuItem("Risk Monitoring", "Ctrl+5")) {
          if (panel_mgr) panel_mgr->apply_layout_preset(LayoutPreset::RISK_MONITORING);
        }
        ImGui::EndMenu();
      }

      ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("Theme")) {
      if (ImGui::MenuItem("Toggle Theme")) {
        ThemeManager::getInstance().toggleTheme();
      }
      ImGui::EndMenu();
    }

    if (ImGui::BeginMenu("Help")) {
      if (ImGui::MenuItem("About")) {
        std::cout << "BTQuant Version 1.0.0" << std::endl;
      }
      ImGui::EndMenu();
    }
  });

  std::cout << "\nStarting main loop..." << std::endl;

  // 7. Main Loop
  // Target 144 FPS
  const auto target_frame_time = std::chrono::microseconds(6944);

  auto last_frame_time = std::chrono::steady_clock::now();

  // Graceful signal exit: previously SIGINT/SIGTERM killed the process with no
  // cleanup at all (handlers ran only on window close). The flag is
  // sig_atomic_t — the only thing a signal handler may legally touch.
  static volatile std::sig_atomic_t g_stop = 0;
  std::signal(SIGINT,  [](int) { g_stop = 1; });
  std::signal(SIGTERM, [](int) { g_stop = 1; });

  while (!dashboard->should_close() && !g_stop) {
    auto frame_begin = std::chrono::steady_clock::now();
    float dt = std::chrono::duration<float>(frame_begin - last_frame_time).count();
    (void)dt;
    last_frame_time = frame_begin;

    // Data Sync — bridge runs its own thread, no sync here
    // data_bridge->sync();  // REMOVED: causes double-sync contention with bridge thread

    // Event Handling
    dashboard->handle_events();

    // Render
    dashboard->render_frame();

    // FPS Limiter
    auto frame_end = std::chrono::steady_clock::now();
    // --- Periodic evidence log: pure render cost (sleep excluded) + slowest
    // panels. The stats existed only inside the menu-gated overlay before —
    // invisible while diagnosing "slow, lagging" from the outside.
    static uint64_t perf_frames = 0, perf_over = 0, perf_max_us = 0, perf_sum_us = 0;
    const uint64_t frame_us =
        (uint64_t)std::chrono::duration_cast<std::chrono::microseconds>(frame_end - frame_begin).count();
    perf_frames++;
    perf_sum_us += frame_us;
    if (frame_us > perf_max_us) perf_max_us = frame_us;
    if (frame_us > 6944) perf_over++;   // 144 FPS budget
    if (perf_frames >= 288) {           // ≈ 2 s
        std::cout << std::format("[PERF] frame avg {:.2f} ms | max {:.2f} ms | über 6.94ms-Budget: {:.1f}%\n",
                                 perf_sum_us / 1000.0 / perf_frames,
                                 perf_max_us / 1000.0,
                                 100.0 * perf_over / perf_frames);
        std::vector<std::pair<std::string, double>> top;
        for (const auto& [id, s] : BTQuant::g_panel_profiler.get_all_panel_stats()) {
            (void)id;
            if (s.render_count > 0)
                top.emplace_back(s.panel_title.empty() ? "?" : s.panel_title,
                                 static_cast<double>(s.total_render_time_us) /
                                     s.render_count / 1000.0);
        }
        std::sort(top.begin(), top.end(),
                  [](const auto& a, const auto& b) { return a.second > b.second; });
        for (size_t i = 0; i < top.size() && i < 5; ++i)
            std::cout << std::format("    top{}  {:<32} avg {:.3f} ms\n",
                                     i + 1, top[i].first, top[i].second);
        perf_frames = perf_sum_us = perf_max_us = perf_over = 0;
    }
    auto elapsed = frame_end - frame_begin;
    if (elapsed < target_frame_time) {
      std::this_thread::sleep_for(target_frame_time - elapsed);
    }
  }

  // 8. Cleanup
  std::cout << "\nCleaning up..." << std::endl;

  // Stop the market-data workers FIRST: they hold raw subscriber
  // callbacks into panels. Destroying the dashboard (below) while a
  // worker can still dispatch = use-after-free in a panel callback and
  // a hang in ~MarketDataProcessor's join.
  market_processor->stop();

  // Save layout on exit
  if (auto* ws = dashboard->get_workspace_component()) {
    if (auto* pm = ws->getPanelManager()) {
      pm->save_layout("default_layout.json");
    }
  }

  dashboard->shutdown();
  data_bridge->stop();

  std::cout << "Shutdown complete. Goodbye!" << std::endl;
  return 0;
}
