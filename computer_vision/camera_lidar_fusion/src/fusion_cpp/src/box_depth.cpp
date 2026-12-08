#include <algorithm>
#include <cmath>

#include "fusion_cpp/box_depth.hpp"

namespace fusion_cpp {

Box2D shrink_box(const Box2D& box, float factor) {
  const float center_x = (box.x1 + box.x2) / 2;
  const float center_y = (box.y1 + box.y2) / 2;
  const float half_w = (box.x2 - box.x1) / 2 * factor;
  const float half_h = (box.y2 - box.y1) / 2 * factor;

  return Box2D{center_x - half_w, center_y - half_h, center_x + half_w, center_y + half_h};
}

std::vector<float> depths_in_box(const std::vector<ProjectedPoint>& points, const Box2D& box) {
  std::vector<float> depths;

  for (const auto& p : points) {
    if (!(box.x1 <= p.u && p.u < box.x2 && box.y1 <= p.v && p.v < box.y2)) continue;
    depths.push_back(p.depth);
  }

  return depths;
}

std::optional<float> robust_depth(std::vector<float> depths, float percentile,
                                  std::size_t min_points) {
  if (depths.empty() || depths.size() < min_points) return std::nullopt;

  // using nth_element() over sort() to save time -> O(n) < O(nlogn)
  const std::size_t index = static_cast<std::size_t>(std::round(percentile * (depths.size() - 1)));
  std::nth_element(depths.begin(), depths.begin() + index, depths.end());
  return depths[index];
}

}  // namespace fusion_cpp
