#include "../../include/components/status_bar_panel.hpp"

#include <chrono>
#include <iomanip>
#include <sstream>

#include "imgui.h"

namespace BTQuant {

StatusBarPanel::StatusBarPanel(const PanelConfig& config,
                               std::shared_ptr<HotSpineDataBridge> bridge,
                               std::shared_ptr<RenderEngine::MarketDataProcessor> processor)
    : PanelBase(config), bridge_(bridge), processor_(processor) {
  config_.resizable = false;
  config_.movable = false;
}

void StatusBarPanel::update(float dt) {
  (void)dt;  // FPS is measured on the wall clock in render() — see below.
  update_connection_status();
  update_performance_metrics();
}

void StatusBarPanel::render() {
  // FPS/frame-time from the WALL CLOCK, ticked once per rendered frame.
  // The old accumulator summed update()'s dt argument and under load
  // displayed 119fps while [PERF] measured frame avg 43ms (23fps) — the
  // metric lied exactly when it mattered ("Perf-S unter Last").
  {
    static auto t0 = std::chrono::steady_clock::now();
    static int frames = 0;
    ++frames;
    const auto now = std::chrono::steady_clock::now();
    const float elapsed = std::chrono::duration<float>(now - t0).count();
    if (elapsed >= 1.0f) {
      fps_ = frames / elapsed;
      frame_time_ms_ = (elapsed / frames) * 1000.0f;
      t0 = now;
      frames = 0;
    }
  }
  // Status bar should be a fixed bar at the top, not a window
  ImGui::SetNextWindowPos(ImVec2(0, 0));
  ImGui::SetNextWindowSize(ImVec2(ImGui::GetIO().DisplaySize.x, 30));

  ImGui::PushStyleVar(ImGuiStyleVar_WindowRounding, 0.0f);
  ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize, 0.0f);
  ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(8, 4));
  ImGui::PushStyleColor(ImGuiCol_WindowBg, ImVec4(0.1f, 0.1f, 0.1f, 1.0f));

  ImGuiWindowFlags flags = ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize |
                           ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoScrollbar |
                           ImGuiWindowFlags_NoScrollWithMouse | ImGuiWindowFlags_NoCollapse;

  ImGui::Begin("StatusBar", nullptr, flags);

  // Left section - Connection status
  render_connection_status();
  ImGui::SameLine();

  ImGui::Separator();
  ImGui::SameLine();

  // Center section - Performance metrics
  render_performance_metrics();
  ImGui::SameLine();

  ImGui::Separator();
  ImGui::SameLine();

  // Right section - Time
  render_time_display();

  ImGui::End();

  ImGui::PopStyleColor(1);
  ImGui::PopStyleVar(3);
}

void StatusBarPanel::update_connection_status() {
  // Check bridge exists
  if (!bridge_) {
    connection_status_ = false;
    connection_text_ = "No Bridge";
    return;
  }

  // Check if we have active symbols (SHM is readable)
  auto active_symbols = bridge_->getActiveSymbols();
  if (active_symbols.empty()) {
    connection_status_ = false;
    connection_text_ = "No Symbols";
    return;
  }

  // Check data freshness via processor metrics
  if (processor_) {
    auto metrics = processor_->getPerformanceMetrics();
    bool data_flowing = (metrics.trades_per_second > 0 || metrics.orderbooks_per_second > 0);
    connection_status_ = data_flowing;
    connection_text_ = data_flowing ? "Live" : "Stale";
  } else {
    connection_status_ = true;
    connection_text_ = "Connected";
  }
}

void StatusBarPanel::update_performance_metrics() {
  if (processor_) {
    performance_metrics_ = processor_->getPerformanceMetrics();
  }
}

void StatusBarPanel::render_connection_status() {
  ImVec4 color =
      connection_status_ ? ImVec4(0.2f, 0.8f, 0.2f, 1.0f) : ImVec4(0.8f, 0.2f, 0.2f, 1.0f);
  ImGui::TextColored(color, "●");
  ImGui::SameLine();
  ImGui::Text("%s", connection_text_.c_str());
}

void StatusBarPanel::render_performance_metrics() {
  ImGui::Text("Trades: %.0f/s", performance_metrics_.trades_per_second);
  ImGui::SameLine();
  ImGui::Text("Books: %.0f/s", performance_metrics_.orderbooks_per_second);
  ImGui::SameLine();
  ImGui::Text("Latency: %.2fms", performance_metrics_.avg_latency_ms);
  ImGui::SameLine();
  ImGui::Text("FPS: %.1f (%.2fms)", fps_, frame_time_ms_);
}

void StatusBarPanel::render_time_display() {
  auto now = std::chrono::system_clock::now();
  auto time_t = std::chrono::system_clock::to_time_t(now);
  auto tm = std::localtime(&time_t);

  std::stringstream ss;
  ss << std::put_time(tm, "%H:%M:%S");

  ImGui::Text("%s", ss.str().c_str());
}

}  // namespace BTQuant