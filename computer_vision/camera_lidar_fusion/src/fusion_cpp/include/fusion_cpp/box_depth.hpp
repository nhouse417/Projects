// Depth of a 2D detection from the LiDAR points projected into the image
// (projection.hpp): keep the points inside a shrunk copy of the box, then take
// a percentile of their depths. Plain C++ (no ROS), so gtest calls it directly.
// The A3 node runs project_points once per frame, these once per box, and then
// back_project (projection.hpp) to turn the box center and depth into a 3D
// position.
#pragma once

#include <cstddef>
#include <optional>
#include <vector>

#include "fusion_cpp/projection.hpp"

namespace fusion_cpp {

// A detection box in image pixels, corner format: x1 < x2, y1 < y2.
struct Box2D {
  float x1;
  float y1;
  float x2;
  float y2;
};

// The box scaled about its center: width and height are multiplied by factor,
// and the center stays where it is. A3 uses about 0.8, which leaves out the
// points near the box's edges, where the background shows around the object.
Box2D shrink_box(const Box2D& box, float factor);

// The depths of the points inside the box, x1 <= u < x2 and y1 <= v < y2
// (half-open, like the image bounds in project_points), in input order.
std::vector<float> depths_in_box(const std::vector<ProjectedPoint>& points, const Box2D& box);

// A depth for the whole box that a few stray points can't move: the given
// percentile of depths. 0.5 is the median; lower values lean toward the
// nearest points. Nearest rank, the same convention as LatencyStats::p95 in
// detector_cpp: sort, then take element round(percentile * (n - 1)).
// percentile must be in [0, 1].
//
// Returns nullopt when there are fewer than min_points depths, and always when
// depths is empty: too few LiDAR points to trust. depths is taken by value, so
// it can be reordered without changing the caller's copy.
std::optional<float> robust_depth(std::vector<float> depths, float percentile,
                                  std::size_t min_points);

}  // namespace fusion_cpp
