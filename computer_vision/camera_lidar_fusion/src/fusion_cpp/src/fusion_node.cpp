#include <chrono>
#include <string>

#include <rcl_interfaces/msg/parameter_descriptor.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <std_msgs/msg/color_rgba.hpp>
#include <tf2_eigen/tf2_eigen.hpp>
#include <visualization_msgs/msg/marker_array.hpp>

#include "fusion_cpp/box_depth.hpp"
#include "fusion_cpp/fusion_node.hpp"
#include "fusion_cpp/projection.hpp"

namespace fusion_cpp {
namespace {

// a descriptor that makes declare_parameter reject values outside [from, to]
rcl_interfaces::msg::ParameterDescriptor float_range(const std::string& description, double from,
                                                     double to) {
  rcl_interfaces::msg::ParameterDescriptor desc;
  desc.description = description;
  rcl_interfaces::msg::FloatingPointRange range;
  range.from_value = from;
  range.to_value = to;
  desc.floating_point_range.push_back(range);
  desc.read_only = true;
  return desc;
}

std_msgs::msg::ColorRGBA class_color(const std::string& class_id) {
  std_msgs::msg::ColorRGBA color;
  if (class_id == "Car") {
    color.r = 0.0f;
    color.g = 1.0f;
    color.b = 0.0f;
    color.a = 1.0f;
  } else if (class_id == "Pedestrian") {
    color.r = 1.0f;
    color.g = 0.0f;
    color.b = 0.0f;
    color.a = 1.0f;
  } else {
    color.r = 1.0f;
    color.g = 1.0f;
    color.b = 1.0f;
    color.a = 1.0f;
  }
  return color;
}

double ms_between(std::chrono::steady_clock::time_point end,
                  std::chrono::steady_clock::time_point start) {
  return std::chrono::duration<double, std::milli>(end - start).count();
}

}  // namespace

FusionNode::FusionNode() : rclcpp::Node("fusion") {
  box_shrink_ = static_cast<float>(declare_parameter<double>(
      "box_shrink", 0.8, float_range("factor that shrinks each 2D box", 0.1, 1.0)));
  depth_percentile_ = static_cast<float>(declare_parameter<double>(
      "depth_percentile", 0.5,
      float_range("percentile of the in-box depths for the object's depth", 0.0, 1.0)));

  rcl_interfaces::msg::ParameterDescriptor min_points_desc;
  min_points_desc.description = "min num of in-box LiDAR points needed for a depth";
  rcl_interfaces::msg::IntegerRange int_range;
  int_range.from_value = 1;
  int_range.to_value = 1000;
  min_points_desc.integer_range.push_back(int_range);
  min_points_desc.read_only = true;
  min_points_ = static_cast<std::size_t>(declare_parameter<int>("min_points", 5, min_points_desc));

  tf_buffer_ = std::make_unique<tf2_ros::Buffer>(get_clock());
  tf_listener_ = std::make_shared<tf2_ros::TransformListener>(*tf_buffer_);

  detections_3d_pub_ =
      create_publisher<vision_msgs::msg::Detection3DArray>("/fusion/detections_3d", 10);

  markers_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>("/fusion/markers", 10);

  detections_sub_.subscribe(this, "/detector/detections");
  camera_info_sub_.subscribe(this, "/kitti/camera/camera_info");
  cloud_sub_.subscribe(this, "/kitti/velodyne/points");
  sync_ = std::make_unique<FrameSync>(detections_sub_, camera_info_sub_, cloud_sub_, 10);
  sync_->registerCallback(&FusionNode::on_frame, this);

  log_timer_ = create_wall_timer(std::chrono::seconds(2), [this] { log_counts(); });
}

void FusionNode::on_frame(const vision_msgs::msg::Detection2DArray::ConstSharedPtr& detections,
                          const sensor_msgs::msg::CameraInfo::ConstSharedPtr& camera_info,
                          const sensor_msgs::msg::PointCloud2::ConstSharedPtr& cloud) {
  ++frames_;

  const auto t0 = std::chrono::steady_clock::now();
  const Eigen::Matrix3d K =
      Eigen::Map<const Eigen::Matrix<double, 3, 3, Eigen::RowMajor>>(camera_info->k.data());

  RCLCPP_INFO_ONCE(get_logger(), "K: fx %.2f fy %.2f cx %.2f cy %.2f, image %ux%u", K(0, 0),
                   K(1, 1), K(0, 2), K(1, 2), camera_info->width, camera_info->height);

  Eigen::Isometry3d t_cam_velo;
  try {
    t_cam_velo = tf2::transformToEigen(tf_buffer_->lookupTransform(
        detections->header.frame_id, cloud->header.frame_id, tf2::TimePointZero));
  } catch (const tf2::TransformException& ex) {
    // At most every 2 s: at 10 Hz the frames before /tf_static arrives would flood the log.
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 2000, "skipping frame: %s", ex.what());
    return;
  }

  sensor_msgs::PointCloud2ConstIterator<float> iter_x(*cloud, "x");
  sensor_msgs::PointCloud2ConstIterator<float> iter_y(*cloud, "y");
  sensor_msgs::PointCloud2ConstIterator<float> iter_z(*cloud, "z");
  std::vector<Eigen::Vector3f> points;
  points.reserve(cloud->width * cloud->height);

  for (; iter_x != iter_x.end(); ++iter_x, ++iter_y, ++iter_z) {
    points.emplace_back(*iter_x, *iter_y, *iter_z);
  }

  const std::vector<ProjectedPoint> projected_points =
      project_points(points, t_cam_velo, K, static_cast<int>(camera_info->width),
                     static_cast<int>(camera_info->height));

  const auto t1 = std::chrono::steady_clock::now();
  project_stats_.add(ms_between(t1, t0));

  vision_msgs::msg::Detection3DArray dets_3d;
  dets_3d.header = detections->header;

  for (std::size_t i = 0; i < detections->detections.size(); ++i) {
    ++boxes_;
    const auto& det = detections->detections[i];
    Box2D det_bbox;
    det_bbox.x1 = det.bbox.center.position.x - (det.bbox.size_x / 2);
    det_bbox.y1 = det.bbox.center.position.y - (det.bbox.size_y / 2);
    det_bbox.x2 = det.bbox.center.position.x + (det.bbox.size_x / 2);
    det_bbox.y2 = det.bbox.center.position.y + (det.bbox.size_y / 2);

    const Box2D shrunk = shrink_box(det_bbox, box_shrink_);
    const std::optional<float> depth =
        robust_depth(depths_in_box(projected_points, shrunk), depth_percentile_, min_points_);

    if (!depth) {
      ++boxes_no_depth_;
      continue;
    }

    const Eigen::Vector3d position =
        back_project(det.bbox.center.position.x, det.bbox.center.position.y, *depth, K);

    vision_msgs::msg::Detection3D det_3d;
    det_3d.header = det.header;
    det_3d.results = det.results;
    det_3d.id = std::to_string(i);
    det_3d.bbox.center.position = tf2::toMsg(position);
    det_3d.bbox.size.x = det.bbox.size_x * (*depth / K(0, 0));
    det_3d.bbox.size.y = det.bbox.size_y * (*depth / K(1, 1));
    det_3d.bbox.size.z = det_3d.bbox.size.x;
    dets_3d.detections.push_back(std::move(det_3d));
  }

  const auto t2 = std::chrono::steady_clock::now();
  boxes_stats_.add(ms_between(t2, t1));

  visualization_msgs::msg::MarkerArray dets3d_markers;
  visualization_msgs::msg::Marker clear;
  clear.action = visualization_msgs::msg::Marker::DELETEALL;
  dets3d_markers.markers.push_back(clear);

  int id_counter = 0;
  for (const auto& det : dets_3d.detections) {
    visualization_msgs::msg::Marker det_marker;
    det_marker.header = det.header;
    det_marker.type = visualization_msgs::msg::Marker::SPHERE;
    det_marker.action = visualization_msgs::msg::Marker::ADD;
    const std::string class_id =
        det.results.empty() ? "unknown" : det.results[0].hypothesis.class_id;
    det_marker.ns = class_id;
    det_marker.id = id_counter;
    det_marker.scale.x = 0.5;
    det_marker.scale.y = 0.5;
    det_marker.scale.z = 0.5;
    det_marker.color = class_color(class_id);
    det_marker.pose.position = det.bbox.center.position;
    dets3d_markers.markers.push_back(std::move(det_marker));
    id_counter++;
  }

  detections_3d_pub_->publish(dets_3d);
  markers_pub_->publish(dets3d_markers);
  const auto t3 = std::chrono::steady_clock::now();
  output_stats_.add(ms_between(t3, t2));
  total_stats_.add(ms_between(t3, t0));
}

void FusionNode::log_counts() {
  // quiet while no frames come in
  if (frames_ == logged_frames_) return;
  logged_frames_ = frames_;
  RCLCPP_INFO(get_logger(), "frames %zu boxes %zu boxes_no_depth %zu", frames_, boxes_,
              boxes_no_depth_);

  // Frames that fail the tf lookup (before /tf_static arrives) return before
  // any timing, so a window can have new frames but no samples.
  if (project_stats_.size() == 0) return;
  RCLCPP_INFO(get_logger(),
              "window %zu | project %.2f / %.2f | boxes %.2f / %.2f | output %.2f / %.2f | "
              "total %.2f / %.2f ms (mean/p95)",
              project_stats_.size(), project_stats_.mean(), project_stats_.p95(),
              boxes_stats_.mean(), boxes_stats_.p95(), output_stats_.mean(), output_stats_.p95(),
              total_stats_.mean(), total_stats_.p95());

  project_stats_.clear();
  boxes_stats_.clear();
  output_stats_.clear();
  total_stats_.clear();
}

}  // namespace fusion_cpp

int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<fusion_cpp::FusionNode>());
  rclcpp::shutdown();
  return 0;
}
