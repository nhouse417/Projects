cmake_minimum_required(VERSION 3.10)
project(fusion_cpp)

# C++17, as ROS 2 Jazzy uses. Named explicitly so compile_commands.json carries
# -std=c++17 and IntelliSense doesn't fall back to an older standard.
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(Eigen3 REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core imgproc)
find_package(rclcpp REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(message_filters REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(tf2_eigen REQUIRED)
find_package(cv_bridge REQUIRED)
find_package(vision_msgs REQUIRED)
find_package(visualization_msgs REQUIRED)
find_package(detector_cpp REQUIRED)

# LiDAR -> image projection. Eigen only, so the tests link it without ROS.
add_library(projection src/projection.cpp)
target_include_directories(projection PUBLIC include)
target_link_libraries(projection PUBLIC Eigen3::Eigen)
target_compile_features(projection PUBLIC cxx_std_17)

# Depth per detection box from the projected points. No ROS either.
add_library(box_depth src/box_depth.cpp)
target_link_libraries(box_depth PUBLIC projection)

# The ROS node: camera image + LiDAR scan in, the image with the projected
# points drawn on it out.
add_executable(projection_node src/projection_node.cpp)
# Only the C++ typesupport of each message package, and dead_strip_dylibs on
# macOS, so the node doesn't load libpython at startup. See
# detector_cpp/CMakeLists.txt.
target_link_libraries(projection_node
  projection
  rclcpp::rclcpp
  message_filters::message_filters
  tf2_ros::tf2_ros
  tf2_eigen::tf2_eigen
  cv_bridge::cv_bridge
  opencv_imgproc
  sensor_msgs::sensor_msgs__rosidl_typesupport_cpp)
if(APPLE)
  target_link_options(projection_node PRIVATE -Wl,-dead_strip_dylibs)
endif()

# A3: 2D detections + LiDAR scan in, 3D detections and RViz markers out.
add_executable(fusion_node src/fusion_node.cpp)
target_link_libraries(fusion_node
  box_depth
  detector_cpp::latency_stats
  rclcpp::rclcpp
  message_filters::message_filters
  tf2_ros::tf2_ros
  tf2_eigen::tf2_eigen
  sensor_msgs::sensor_msgs__rosidl_typesupport_cpp
  vision_msgs::vision_msgs__rosidl_typesupport_cpp
  visualization_msgs::visualization_msgs__rosidl_typesupport_cpp)
if(APPLE)
  target_link_options(fusion_node PRIVATE -Wl,-dead_strip_dylibs)
endif()

install(TARGETS projection_node fusion_node DESTINATION lib/${PROJECT_NAME})

if(BUILD_TESTING)
  # Not ament_add_gtest(); see detector_cpp/CMakeLists.txt for why.
  find_package(ament_cmake_gtest REQUIRED)
  find_package(GTest REQUIRED)

  add_executable(test_projection test/test_projection.cpp)
  target_link_libraries(test_projection projection GTest::gtest_main)
  ament_add_gtest_test(test_projection)

  add_executable(test_box_depth test/test_box_depth.cpp)
  target_link_libraries(test_box_depth box_depth GTest::gtest_main)
  ament_add_gtest_test(test_box_depth)
endif()

ament_package()
