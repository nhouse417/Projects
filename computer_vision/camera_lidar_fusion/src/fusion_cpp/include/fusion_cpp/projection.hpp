// Projects LiDAR points into the camera image. Plain C++ with Eigen (no ROS
// or OpenCV), so gtest calls it directly. A2 draws the result as an overlay;
// A3 uses it to find the points inside each detection box.
#pragma once

#include <vector>

#include <Eigen/Core>
#include <Eigen/Geometry>

namespace fusion_cpp {

// One LiDAR point that lands in the image.
struct ProjectedPoint {
  float u;      // pixel column, left to right, not rounded
  float v;      // pixel row, top to bottom, not rounded
  float depth;  // camera z in meters: the distance along the optical axis, not the range
  int index;    // index of the point in the input, to look up its 3D position
};

// Moves each point from the LiDAR frame into the camera frame,
//   X_cam = T_cam_velo * X_velo,
// then projects it with the intrinsics K (pinhole, no distortion):
//   [u*z, v*z, z]^T = K * X_cam.
//
// T_cam_velo maps LiDAR-frame points to camera-frame points. From tf2 that's
// lookupTransform("camera_02", "velodyne", ...): target frame first.
//
// Keeps only points in front of the camera (z > 0) that land inside the image,
// 0 <= u < image_w and 0 <= v < image_h. Points just in front of the camera
// (tiny z) project far outside the image and fail that test. The output keeps
// the input order.
std::vector<ProjectedPoint> project_points(const std::vector<Eigen::Vector3f>& points_velo,
                                           const Eigen::Isometry3d& T_cam_velo,
                                           const Eigen::Matrix3d& K, int image_w, int image_h);

// The projection run backwards for one pixel: the camera-frame point on pixel
// (u, v)'s ray whose camera z is depth,
//   X_cam = depth * K^-1 * [u, v, 1]^T.
// depth is camera z, as in ProjectedPoint::depth, not the distance along the
// ray. Projecting the result with K lands back on (u, v).
Eigen::Vector3d back_project(float u, float v, float depth, const Eigen::Matrix3d& K);

}  // namespace fusion_cpp
