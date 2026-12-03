#include "vulkan_dashboard_advanced.hpp"

#include <cstdint>
#include <iostream>
#include <ranges>
#include <span>

#include "backends/imgui_impl_glfw.h"
#include "backends/imgui_impl_vulkan.h"
#include "components/footprint_panel.hpp"
#include "components/interaction_manager.hpp"
#include "components/MarketMicrostructureRenderer.h"
#include "components/quant_workspace_component.hpp"
#include "components/tpo_panel.hpp"
#include "imgui.h"
#include "imgui_internal.h"
#include "implot.h"
#include "performance_monitor.hpp"
#include "performance/debug_overlay.hpp"
#include "symbol_registry.hpp"
#include "ui/layout_manager.hpp"

namespace BTQuant {

VulkanDashboard::VulkanDashboard(uint32_t width, uint32_t height,
                                 std::shared_ptr<HotSpineDataBridge> bridge,
                                 std::shared_ptr<RenderEngine::MarketDataProcessor> processor,
                                 const VulkanDashboardConfig& config)
    : width_(width),
      height_(height),
      hotspine_bridge_(bridge),
      market_data_processor_(processor),
      config_(config) {}

VulkanDashboard::~VulkanDashboard() { shutdown(); }

std::expected<void, std::string> VulkanDashboard::initialize() {
  std::println("[VulkanDashboard] Initializing Advanced Terminal Renderer...");

  // 1. ImGui Context Lifecycle Setup (MUST BE BEFORE VULKAN INIT)
  IMGUI_CHECKVERSION();
  ImGui::CreateContext();
  ImPlot::CreateContext();
  std::println("[DBG] contexts created");

  ImGuiIO& io = ImGui::GetIO();
  io.ConfigFlags |= ImGuiConfigFlags_DockingEnable;
  // io.ConfigFlags |= ImGuiConfigFlags_ViewportsEnable; // Optional:
  // Multi-viewport

  // Style Definitions (Managed by ThemeManager) - Apply MMT Deep Void
  ThemeManager::getInstance().initialize();
  ThemeManager::getInstance().apply_unified_theme("Deep Void");
  std::println("[DBG] theme applied");

  // 2. HW Layer Init
  init_window();
  std::println("[DBG] window created");

  // Use the established VulkanCore initialization
  vulkan_core_ = std::make_unique<VulkanCore>(config_);
  std::println("[DBG] vulkan_core constructed, initializing...");
  vulkan_core_->initialize(window_, width_, height_);
  std::println("[VulkanDashboard] Vulkan initialized.");

  timeline_semaphore_ = std::make_unique<TimelineSemaphore>(vulkan_core_->get_device());

  // Initialize Glfw ImGui Backend
  std::println("[VulkanDashboard] Initializing ImGui GLFW Backend...");
  ImGui_ImplGlfw_InitForVulkan(window_, true);
  std::println("[VulkanDashboard] ImGui GLFW Backend initialized.");

  init_components();
  return {};
}

void VulkanDashboard::init_components() {
  std::println("[VulkanDashboard] Initializing Components...");

  micro_renderer_ = std::make_unique<RenderEngine::MarketMicrostructureRenderer>(
      vulkan_core_.get(), market_data_processor_);
  if (auto result = micro_renderer_->initialize(); !result) [[unlikely]] {
    std::println("[VulkanDashboard] CRITICAL: Micro Renderer failed to initialize: {}",
                 RenderEngine::to_string(result.error()));
    micro_renderer_.reset();  // Don't keep a broken renderer
  }

  workspace_ = std::make_unique<QuantWorkspaceComponent>(hotspine_bridge_, market_data_processor_);

  // LAYOUT BOOTSTRAP: deliberately no auto-load and no preset here.
  // main applies MODERN_TRADING exactly once after initialize()
  // (clear_panels + preset). Auto-loading default_layout.json stacked
  // stale overlapping panels on top of the preset — the "random trash
  // on top" the operator saw. Manual File → Load Layout stays.

  // Register Hotkeys
  auto& im = InteractionManager::getInstance();

  // Ctrl+1 to Ctrl+5 for layout switching or panel focus (Placeholder)
  // Ctrl+1 to Ctrl+5 for layout switching
  auto* workspace = workspace_.get();  // Capture for lambda
  im.registerHotKey(
      ImGuiKey_1,
      [workspace]() {
        if (workspace->getPanelManager()) {
          // workspace->getPanelManager()->load_layout("layout_desktop_3x5.json");
          std::cout << "[Layout] Switched to Desktop 3x5" << std::endl;
          workspace->getPanelManager()->auto_arrange_panels();  // Simple verification action
        }
      },
      "Layout 1 (3x5 Grid)", true);

  im.registerHotKey(
      ImGuiKey_2,
      [workspace]() {
        if (workspace->getPanelManager()) {
          // workspace->getPanelManager()->load_layout("layout_focus_chart.json");
          std::cout << "[Layout] Switched to Chart Focus" << std::endl;
        }
      },
      "Layout 2 (Chart Focus)", true);

  // Space to Toggle Theme
  im.registerHotKey(
      ImGuiKey_Space,
      []() {
        ThemeManager::getInstance().toggleTheme();
        std::cout << "Hotkey: Theme Toggled" << std::endl;
      },
      "Toggle Theme");

  // Alt+Enter for Fullscreen (Requires window handle, capture this)
  GLFWwindow* win = window_;
  im.registerHotKey(
      ImGuiKey_Enter,
      [win]() {
        if (glfwGetWindowMonitor(win)) {
          glfwSetWindowMonitor(win, nullptr, 100, 100, 1280, 720, 0);
        } else {
          GLFWmonitor* monitor = glfwGetPrimaryMonitor();
          const GLFWvidmode* mode = glfwGetVideoMode(monitor);
          glfwSetWindowMonitor(win, monitor, 0, 0, mode->width, mode->height, mode->refreshRate);
        }
      },
      "Toggle Fullscreen", false, true);  // Alt+Enter

  // Quick-save hotkeys: F5-F8 to save layouts, Shift+F5-F8 to load layouts
  // Using LayoutManager singleton for proper preset management
  im.registerHotKey(ImGuiKey_F5, []() {
    auto& layoutManager = UI::LayoutManager::getInstance();
    if (ImGui::GetIO().KeyShift) {
      // Shift+F5 - Load layout
      if (layoutManager.quick_load_layout(1)) {
        std::cout << "[Layout] Loaded Quick Save 1 (Shift+F5)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to load Quick Save 1 (Shift+F5)" << std::endl;
      }
    } else {
      // F5 - Save layout
      if (layoutManager.quick_save_layout(1)) {
        std::cout << "[Layout] Saved to Quick Save 1 (F5)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to save to Quick Save 1 (F5)" << std::endl;
      }
    }
  }, "Quick Save/Load Layout 1", false, false, false); // F5/F5+Shift

  im.registerHotKey(ImGuiKey_F6, []() {
    auto& layoutManager = UI::LayoutManager::getInstance();
    if (ImGui::GetIO().KeyShift) {
      // Shift+F6 - Load layout
      if (layoutManager.quick_load_layout(2)) {
        std::cout << "[Layout] Loaded Quick Save 2 (Shift+F6)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to load Quick Save 2 (Shift+F6)" << std::endl;
      }
    } else {
      // F6 - Save layout
      if (layoutManager.quick_save_layout(2)) {
        std::cout << "[Layout] Saved to Quick Save 2 (F6)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to save to Quick Save 2 (F6)" << std::endl;
      }
    }
  }, "Quick Save/Load Layout 2", false, false, false); // F6/F6+Shift

  im.registerHotKey(ImGuiKey_F7, []() {
    auto& layoutManager = UI::LayoutManager::getInstance();
    if (ImGui::GetIO().KeyShift) {
      // Shift+F7 - Load layout
      if (layoutManager.quick_load_layout(3)) {
        std::cout << "[Layout] Loaded Quick Save 3 (Shift+F7)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to load Quick Save 3 (Shift+F7)" << std::endl;
      }
    } else {
      // F7 - Save layout
      if (layoutManager.quick_save_layout(3)) {
        std::cout << "[Layout] Saved to Quick Save 3 (F7)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to save to Quick Save 3 (F7)" << std::endl;
      }
    }
  }, "Quick Save/Load Layout 3", false, false, false); // F7/F7+Shift

  im.registerHotKey(ImGuiKey_F8, []() {
    auto& layoutManager = UI::LayoutManager::getInstance();
    if (ImGui::GetIO().KeyShift) {
      // Shift+F8 - Load layout
      if (layoutManager.quick_load_layout(4)) {
        std::cout << "[Layout] Loaded Quick Save 4 (Shift+F8)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to load Quick Save 4 (Shift+F8)" << std::endl;
      }
    } else {
      // F8 - Save layout
      if (layoutManager.quick_save_layout(4)) {
        std::cout << "[Layout] Saved to Quick Save 4 (F8)" << std::endl;
      } else {
        std::cout << "[Layout] Failed to save to Quick Save 4 (F8)" << std::endl;
      }
    }
  }, "Quick Save/Load Layout 4", false, false, false); // F8/F8+Shift

  // F12 - Toggle Debug Overlay
  im.registerHotKey(ImGuiKey_F12, [this]() {
    g_debug_overlay.toggle_visibility();
    std::cout << "[Debug Overlay] Toggled visibility: "
              << (g_debug_overlay.is_visible() ? "ON" : "OFF") << std::endl;
  }, "Toggle Debug Overlay", false, false, false); // F12

  // Delete key - Remove currently focused panel
  im.registerHotKey(ImGuiKey_Delete, [this]() {
    // Find the currently focused panel and remove it
    // We need to iterate through all panels to find which one currently has focus
    auto panel_manager = workspace_->getPanelManager();
    if (panel_manager) {
      auto all_panel_ids = panel_manager->get_all_panel_ids();

      // Find the currently focused window by checking ImGui's focused window
      ImGuiWindow* focused_window = GImGui->NavWindow;
      const char* focused_window_name = focused_window ? focused_window->Name : nullptr;

      for (uint32_t panel_id : all_panel_ids) {
        auto panel = panel_manager->get_panel_by_id(panel_id);
        if (panel) {
          // Check if this panel's window is currently focused
          std::string expected_window_name =
              panel->get_config().title + "###panel_" +
              std::to_string(reinterpret_cast<uintptr_t>(panel));

          if (focused_window_name &&
              std::string(focused_window_name) == expected_window_name) {
            // Found the focused panel, remove it
            panel_manager->remove_panel(panel_id);
            std::cout << "[Hotkey] Removed focused panel: " << panel->get_config().title << std::endl;
            break;
          }
        }
      }
    }
  }, "Remove Focused Panel", false, false, false); // Delete
}

// Sub-phase accumulators for the [PHASE] log: file scope so marks inside
// early-return branches can accumulate; reset together with the print.
static double g_phase_lob_ms = 0, g_phase_mprep_ms = 0, g_phase_comp_ms = 0;
static double g_phase_wsupd_ms = 0, g_phase_widget_ms = 0;
static double g_spike_upd_last = 0, g_spike_gui_last = 0;
static double g_spike_poll_last = -1.0;
static double ms_between(std::chrono::steady_clock::time_point a,
                         std::chrono::steady_clock::time_point b) {
  return std::chrono::duration<double, std::milli>(b - a).count();
}

void VulkanDashboard::render_frame() {
  const auto t0 = std::chrono::steady_clock::now();
  if (window_resized_) {
    vulkan_core_->recreate_swapchain(width_, height_);
    window_resized_ = false;
  }

  uint32_t imageIndex;
  VkResult result = vulkan_core_->PrepareFrame(imageIndex);
  const auto s_acquire = std::chrono::steady_clock::now();

  if (result == VK_ERROR_OUT_OF_DATE_KHR) {
    vulkan_core_->recreate_swapchain(width_, height_);
    return;
  } else if (result != VK_SUCCESS && result != VK_SUBOPTIMAL_KHR) {
    // Silently ignore or log - swapchain might be rebuilding
    return;
  }

  // Start ImGui frame
  ImGui_ImplVulkan_NewFrame();
  ImGui_ImplGlfw_NewFrame();
  ImGui::NewFrame();

  // Dispatch compute before render pass while command buffer is open
  if (micro_renderer_) {
    pollDataToRenderer();
    const auto s_lob = std::chrono::steady_clock::now();
    g_spike_poll_last = ms_between(s_acquire, s_lob);
    if (auto result = micro_renderer_->prepare(); !result) {
      std::cout << "[VulkanDashboard] Micro renderer prepare failed: "
                << RenderEngine::to_string(result.error()) << "\n";
    }
    const auto s_mprep = std::chrono::steady_clock::now();
    micro_renderer_->executeCompute(vulkan_core_->get_current_command_buffer());
    VkMemoryBarrier barrier{
        .sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT,
        .dstAccessMask = VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT};
    vkCmdPipelineBarrier(vulkan_core_->get_current_command_buffer(),
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT,
                         0, 1, &barrier, 0, nullptr, 0, nullptr);
    const auto s_compute = std::chrono::steady_clock::now();
    // (Werte über File-Scope an die [PHASE]-Ausgabe weiterreichen)
    g_phase_lob_ms   += ms_between(s_acquire, s_lob);
    g_phase_mprep_ms += ms_between(s_lob, s_mprep);
    g_phase_comp_ms  += ms_between(s_mprep, s_compute);
  }

  const auto t1 = std::chrono::steady_clock::now();
  // Process updates and UI
  float dt = vulkan_core_->get_frame_time_ms() / 1000.0f;
  if (workspace_) {
    workspace_->update(dt);
    const auto s_upd = std::chrono::steady_clock::now();
    workspace_->render_gui();
    const auto s_gui = std::chrono::steady_clock::now();
    g_phase_wsupd_ms  += ms_between(t1, s_upd);
    g_phase_widget_ms += ms_between(s_upd, s_gui);
    g_spike_upd_last = ms_between(t1, s_upd);
    g_spike_gui_last = ms_between(s_upd, s_gui);
  }

  const auto t2 = std::chrono::steady_clock::now();
  // Finalize ImGui and Record Graphics commands
  ImGui::Render();

  vulkan_core_->RecordCommandBuffer(imageIndex, ImGui::GetDrawData(), [this](VkCommandBuffer cmd) {
    if (micro_renderer_) {
      micro_renderer_->executeGraphics(cmd);
    }
  });
  const auto t3 = std::chrono::steady_clock::now();
  vulkan_core_->PresentFrame(imageIndex);
  const auto t4 = std::chrono::steady_clock::now();

  // [SPIKE]: permanent budget-violation watcher — silent while healthy,
  // attributes every >9ms frame to its phase, ≤1 line/s (never goes
  // blind: no print cap; the TEMP version's cap40 hid later spikes).
  {
    static auto last_spike_print = std::chrono::steady_clock::time_point{};
    auto sp_ms = [](auto a, auto b) {
      return std::chrono::duration<double, std::milli>(b - a).count();
    };
    const double sp_total = sp_ms(t0, t4);
    if (sp_total > 11.0) {
      const auto nowsp = std::chrono::steady_clock::now();
      if (nowsp - last_spike_print > std::chrono::milliseconds(1000)) {
        last_spike_print = nowsp;
        std::cout << std::format(
            "[SPIKE] total {:.1f} | acquire {:.1f} | poll {:.1f} | mid-rest {:.1f} | upd {:.1f} | "
            "gui {:.1f} | record {:.1f} | present {:.1f} ms\n",
            sp_total, sp_ms(t0, s_acquire), std::max(0.0, g_spike_poll_last),
            sp_ms(s_acquire, t1) - std::max(0.0, g_spike_poll_last), g_spike_upd_last,
            g_spike_gui_last, sp_ms(t2, t3), sp_ms(t3, t4));
      }
    }
  }

  // Phase-Attribution (same ~2s cadence as main's [PERF] line): decides
 // whether "lag" is CPU (compute/ui_build/record) or the PRESENT wait.
  static uint64_t phase_n = 0;
  static double p_prep = 0, p_compute = 0, p_ui = 0, p_record = 0, p_present = 0;
  auto ms = [](auto a, auto b) {
    return std::chrono::duration<double, std::milli>(b - a).count();
  };
  p_prep += ms(t0, t1); p_compute += 0; p_ui += ms(t1, t2);
  p_record += ms(t2, t3); p_present += ms(t3, t4);
  if (++phase_n >= 288) {
    std::cout << std::format(
        "[PHASE] acquire+entry {:.2f} | lob_poll {:.2f} | micro_prep {:.2f} | compute {:.2f} | "
        "ws_update {:.2f} | widgets {:.2f} | record {:.2f} | present {:.2f} ms (Ø/Fenster)\n",
        p_prep / phase_n, g_phase_lob_ms / phase_n, g_phase_mprep_ms / phase_n,
        g_phase_comp_ms / phase_n, g_phase_wsupd_ms / phase_n, g_phase_widget_ms / phase_n,
        p_record / phase_n, p_present / phase_n);
    phase_n = 0; p_prep = p_ui = p_record = p_present = 0;
    g_phase_lob_ms = g_phase_mprep_ms = g_phase_comp_ms = 0;
    g_phase_wsupd_ms = g_phase_widget_ms = 0;
  }
}
void VulkanDashboard::handle_events() { glfwPollEvents(); }

bool VulkanDashboard::should_close() const { return glfwWindowShouldClose(window_); }

void VulkanDashboard::shutdown() {
  static bool already_shutdown = false;
  if (already_shutdown) {
    return;
  }
  already_shutdown = true;

  std::cout << "[VulkanDashboard] Shutting down..." << std::endl;

  if (vulkan_core_) {
    vulkan_core_->wait_idle();
  }

  workspace_.reset();
  // These are DIRECT members that unwind AFTER vulkan_core_ (reverse
  // declaration order: sync/micro/timeline are declared at hpp:280-282,
  // vulkan_core_ at 278) — once cleanup() below has destroyed the device,
  // their destructors would call vkDestroySemaphore on an invalid device and
  // abort. Reset them explicitly while the device is still alive.
  micro_renderer_.reset();
  sync_context_.reset();
  timeline_semaphore_.reset();

  ImGui_ImplVulkan_Shutdown();
  ImGui_ImplGlfw_Shutdown();
  ImPlot::DestroyContext();
  ImGui::DestroyContext();

  // Destroy Vulkan while GLFW's X connection is still alive: surface/device
  // teardown after glfwTerminate() corrupts the heap inside the NVIDIA stack
  // ("double free or corruption (!prev)" during vkDestroyDevice). The
  // destructor's second cleanup() call is a no-op — handles are nulled.
  if (vulkan_core_) {
    vulkan_core_->cleanup();
  }

  if (window_) {
    glfwDestroyWindow(window_);
    glfwTerminate();
  }
}

void VulkanDashboard::init_window() {
  if (!glfwInit()) {
    std::cerr << "[VulkanDashboard] Failed to initialize GLFW" << std::endl;
    exit(EXIT_FAILURE);
  }

  glfwWindowHint(GLFW_CLIENT_API, GLFW_NO_API);
  window_ = glfwCreateWindow(width_, height_, "BTQuant Advanced Terminal", nullptr, nullptr);
  glfwSetWindowUserPointer(window_, this);
  glfwSetFramebufferSizeCallback(window_, framebuffer_size_callback);
}

void VulkanDashboard::framebuffer_size_callback(GLFWwindow* window, int width, int height) {
  auto app = reinterpret_cast<VulkanDashboard*>(glfwGetWindowUserPointer(window));
  app->window_resized_ = true;
  app->width_ = width;
  app->height_ = height;
}


void VulkanDashboard::pollDataToRenderer() {
  using namespace BTQuant::RenderEngine;
  if (!micro_renderer_ || !market_data_processor_) return;

  // 10 Hz CADENCE: this path did a FULL SymbolAnalytics copy every frame
  // (recent_trades10k + candles of ALL timeframes ≈1.5-2MB held under the
  // shard shared_lock — reader-vs-writer contention at 800 books/s spiked
  // this to 10-26ms and also spiked Time&Sales' own analytics copy) PLUS
  // a std::map footprint-cluster rebuild over up-to10k trades per frame.
  // The outputs (LOB push, trade stream, footprint clusters) feed the
  // micro-renderer background grids —100ms latency is invisible there.
  {
    static auto last_poll = std::chrono::steady_clock::time_point{};
    const auto now_poll = std::chrono::steady_clock::now();
    if (now_poll - last_poll < std::chrono::milliseconds(100)) return;
    last_poll = now_poll;
  }

  // ONE symbol source: follow the panel manager's global selection.
  // active_symbol_ was stuck at its "BTC-USDT" default forever (the
  // dashboard-level setter was never called), so the LOB push resolved
  // the ghost id and the orderbook panel waited forever on
  // "Polling Data Processor...".
  if (auto* pm = workspace_ ? workspace_->getPanelManager() : nullptr) {
    const std::string& global_sym = pm->get_active_symbol_name();
    if (!global_sym.empty() && global_sym != active_symbol_) {
      active_symbol_ = global_sym;
    }
    // Drive the LOB push from the AUTHORITATIVE id, not a name lookup:
    // name→id re-resolution picked a DIFFERENT "BTCUSDT" exchange
    // (864635639 with a 15-level book) than the panels' active id
    // (1455297074) — the orderbook panel then waited forever.
    const uint32_t pm_id = pm->get_active_symbol_id();
    if (pm_id != 0 && pm_id != cached_ob_symbol_id_) {
      cached_ob_symbol_id_ = pm_id;
      cached_ob_symbol_name_ = active_symbol_;
      last_pushed_ob_ts_ = -1;
    }
  }

  // Registry-Auflösung nur bei Symbolwechsel (vorher: pro Frame Lookup +
  // Voll-Scan über alle registrierten Symbole).
  if (active_symbol_ != cached_ob_symbol_name_) {
    cached_ob_symbol_name_ = active_symbol_;
    cached_ob_symbol_id_ = 0;
    last_pushed_ob_ts_ = -1;
    auto id_opt = SymbolRegistry::instance().get_symbol_id("Binance", active_symbol_);
    if (!id_opt) {
      for (const auto& info : SymbolRegistry::instance().get_all_symbols()) {
        if (info.symbol == active_symbol_) { cached_ob_symbol_id_ = info.id; break; }
      }
    } else {
      cached_ob_symbol_id_ = *id_opt;
    }
  }
  const uint32_t symbol_id = cached_ob_symbol_id_;
  if (symbol_id == 0) return;

  auto analytics = market_data_processor_->getSymbolAnalytics(symbol_id);
  {
    static int64_t last_ms = 0;
    const int64_t now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                std::chrono::steady_clock::now().time_since_epoch())
                                .count();
    if (now_ms - last_ms > 2000) {
      last_ms = now_ms;
      std::cout << std::format(
          "[LOBPUSH] id={} last_ts={} pushed_ts={} cons_bids={} cons_asks={}\n",
          symbol_id, analytics.last_update_time, last_pushed_ob_ts_,
          analytics.consolidated_bids.size(), analytics.consolidated_asks.size());
    }
  }
  if (analytics.last_update_time == 0) return;
  if (analytics.last_update_time == last_pushed_ob_ts_) return;  // kein neues Buch

  if (!analytics.consolidated_bids.empty() || !analytics.consolidated_asks.empty()) {
    OrderbookData ob;
    ob.timestamp = static_cast<int64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
    for (auto const& [price, size] : analytics.consolidated_bids)
      ob.bids.push_back(PriceLevel{price, size});
    for (auto const& [price, size] : analytics.consolidated_asks)
      ob.asks.push_back(PriceLevel{price, size});
    micro_renderer_->updateLOBData(ob);
    last_pushed_ob_ts_ = analytics.last_update_time;
  }

  if (!analytics.recent_trades.empty()) {
    size_t count = std::min(static_cast<size_t>(1000), analytics.recent_trades.size());
    std::vector<TradeData> trades;
    trades.reserve(count);
    for (size_t i = analytics.recent_trades.size() - count; i < analytics.recent_trades.size(); ++i) {
      const auto& t = analytics.recent_trades[i];
      TradeData td; td.symbol = t.symbol; td.symbol_id = t.symbol_id;
      td.timestamp = t.timestamp; td.price = t.price; td.size = t.size; td.is_buy = t.is_buy;
      trades.push_back(td);
    }
    micro_renderer_->updateTradeData(std::span<const TradeData>(trades));
  }

  auto candle_opt = market_data_processor_->getCurrentCandle(symbol_id, RenderEngine::TimeFrame::TF_1SEC);
  if (candle_opt) {
    const uint64_t now_us = analytics.last_update_time;
    const uint64_t timeframe_us = 1'000'000;
    const uint64_t window_us = 30'000'000;
    constexpr float tickSize = 0.5f;

    struct ClusterKey { uint64_t time; int32_t price_bin; auto operator<=>(const ClusterKey&) const = default; };
    struct ClusterValue { uint32_t bidVol=0, askVol=0, count=0, buyCount=0, sellCount=0; float maxTradeVol=0, totalTradeSize=0; };
    std::map<ClusterKey, ClusterValue> aggregator;

    for (const auto& t : std::views::reverse(analytics.recent_trades)) {
      if (t.timestamp <= now_us - window_us) break;
      const uint64_t timeBin = (t.timestamp / timeframe_us) * timeframe_us;
      const int32_t priceBin = static_cast<int32_t>(std::round(t.price / tickSize));
      auto& val = aggregator[ClusterKey{timeBin, priceBin}];
      if (t.is_buy) { val.bidVol += static_cast<uint32_t>(t.size); val.buyCount++; }
      else          { val.askVol += static_cast<uint32_t>(t.size); val.sellCount++; }
      val.count++;
      if (t.size > val.maxTradeVol) val.maxTradeVol = static_cast<float>(t.size);
      val.totalTradeSize += static_cast<float>(t.size);
    }

    std::vector<CandleCluster> clusters;
    clusters.reserve(aggregator.size());
    for (auto const& [key, val] : aggregator) {
      const float rel_time = static_cast<float>(key.time - (now_us - window_us)) / 1'000'000.0f;
      clusters.emplace_back(rel_time, static_cast<float>(key.price_bin) * tickSize,
                            static_cast<float>(timeframe_us) / 1'000'000.0f * 0.9f, tickSize * 0.9f,
                            val.bidVol, val.askVol, val.count, 0.0f, true,
                            val.buyCount, val.sellCount, val.maxTradeVol,
                            (key.time - timeframe_us) * 1000, key.time * 1000);
    }
    if (!clusters.empty())
      micro_renderer_->updateFootprintClusters(std::span<const CandleCluster>(clusters));
  }
}

void VulkanDashboard::render_performance_overlay() {
  if (!show_performance_overlay_) {
    return;
  }

  ImGui::SetNextWindowPos(ImVec2(10, 40), ImGuiCond_FirstUseEver);
  ImGui::SetNextWindowSize(ImVec2(300, 200), ImGuiCond_FirstUseEver);

  if (ImGui::Begin("Performance", nullptr,
                   ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize |
                       ImGuiWindowFlags_NoDocking | ImGuiWindowFlags_AlwaysAutoResize)) {
    double fps = g_performance_monitor.get_fps();
    double frame_time = g_performance_monitor.get_frame_time_ms();

    ImGui::Text("FPS: %.1f", fps);
    ImGui::Text("Frame Time: %.2f ms", frame_time);

    ImGui::Separator();

    auto metrics = g_performance_monitor.get_metrics();
    for (const auto& m : metrics) {
      ImGui::Text("%s: %.2f %s", m.name.c_str(), m.value, m.unit.c_str());
    }

    ImGui::Separator();
    ImGui::Text("Symbol: %s", active_symbol_.c_str());

    if (market_data_processor_) {
      auto stats = market_data_processor_->getPerformanceMetrics();
      ImGui::Text("Trades/sec: %.0f", stats.trades_per_second);
      ImGui::Text("Orderbook Updates/sec: %.0f", stats.orderbooks_per_second);
    }
  }

  ImGui::End();

  if (workspace_ && workspace_->getPanelManager()) {
    g_debug_overlay.set_active_panels_count(workspace_->getPanelManager()->get_panel_count());
  }
  if (micro_renderer_) {
    auto stats = micro_renderer_->getStats();
    g_debug_overlay.set_renderer_stats(stats.framesRendered, stats.lobUpdates,
                                       stats.tradeUpdates, stats.footprintCellsRendered);
  }
  g_debug_overlay.set_active_indicators_count(0);
  g_debug_overlay.set_active_alerts_count(0);
}

void VulkanDashboard::render_layout_indicator() {
  // Get the active layout name from the LayoutManager
  auto& layoutManager = UI::LayoutManager::getInstance();
  std::string active_layout = layoutManager.get_active_layout_name();

  // Get the active quick save slot
  int active_slot = layoutManager.get_active_quick_slot();
  std::string slot_info = "";
  if (active_slot > 0) {
      slot_info = " (QS" + std::to_string(active_slot) + ")";
  }

  // Position the layout indicator in the top-right corner
  ImGui::SetNextWindowPos(ImVec2(ImGui::GetIO().DisplaySize.x - 250, 30), ImGuiCond_Always);
  ImGui::SetNextWindowSize(ImVec2(240, 40), ImGuiCond_Always);

  // Create a transparent overlay window for the layout indicator
  ImGui::Begin("##LayoutIndicator", nullptr,
               ImGuiWindowFlags_NoTitleBar |
               ImGuiWindowFlags_NoResize |
               ImGuiWindowFlags_NoMove |
               ImGuiWindowFlags_NoScrollbar |
               ImGuiWindowFlags_NoScrollWithMouse |
               ImGuiWindowFlags_NoCollapse |
               ImGuiWindowFlags_AlwaysAutoResize |
               ImGuiWindowFlags_NoSavedSettings |
               ImGuiWindowFlags_NoInputs |
               ImGuiWindowFlags_NoFocusOnAppearing |
               ImGuiWindowFlags_NoNav);

  // Draw the layout indicator with MMT Deep Void background
  ImGui::PushStyleColor(ImGuiCol_WindowBg, ImVec4(0.043f, 0.055f, 0.067f, 0.7f));

  // Change text color based on whether a quick save slot is active
  if (active_slot > 0) {
      ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(0.0f, 0.9f, 0.4f, 1.0f)); // Neon Mint for active quick save
  } else {
      ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(0.82f, 0.84f, 0.86f, 1.0f)); // MMT text color
  }

  ImGui::Text("Layout: %s%s", active_layout.c_str(), slot_info.c_str());

  ImGui::PopStyleColor(2);
  ImGui::End();
}

}  // namespace BTQuant
