#include "fusion_cpp/projection.hpp"

// Stub: it compiles and returns nothing, so test_projection starts red. Fill
// in the body; the contract is in projection.hpp.

namespace fusion_cpp {

std::vector<ProjectedPoint> project_points(const std::vector<Eigen::Vector3f>& /*points_velo*/,
                                           const Eigen::Isometry3d& /*T_cam_velo*/,
                                           const Eigen::Matrix3d& /*K*/, int /*image_w*/,
                                           int /*image_h*/) {
  return {};
}

}  // namespace fusion_cpp
