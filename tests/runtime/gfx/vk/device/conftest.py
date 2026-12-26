"""The recorder ring's packet ops and structs (vk_rec_int.h) and the reuse window (vk_rec_reuse.h), cut from the real
headers over stand-in Vulkan types: the Windows CI has no Vulkan headers."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
DEVICE = ROOT / "runtime/gfx/vk/device"

# The Vulkan types the recorder's packets and commands name, with the fields its code reads.
VK_TYPES = r"""
#include <stddef.h>
#include <stdint.h>
typedef struct Cb *VkCommandBuffer;
typedef struct Pipe *VkPipeline;
typedef void *VkPipelineLayout, *VkDescriptorSet, *VkBuffer, *VkImage, *VkDescriptorUpdateTemplate, *VkDevice,
             *VkBufferView, *VkImageView, *VkSampler;
typedef uint64_t VkDeviceSize, VkPipelineStageFlags2, VkAccessFlags2;
typedef uint32_t VkBool32, VkShaderStageFlags, VkColorComponentFlags, VkFormat;
typedef int VkPipelineBindPoint, VkImageLayout, VkFilter, VkPolygonMode, VkPipelineStageFlagBits, VkStructureType,
            VkDescriptorType;
enum { VK_PIPELINE_BIND_POINT_GRAPHICS = 0, VK_PIPELINE_BIND_POINT_COMPUTE = 1 };
typedef struct { float x, y, width, height, minDepth, maxDepth; } VkViewport;
typedef struct { int32_t x, y; uint32_t width, height; } VkRect2D;
typedef struct { uint32_t aspectMask, baseMipLevel, levelCount, baseArrayLayer, layerCount; } VkImageSubresourceRange;
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { VkImageSubresourceLayers srcSubresource; VkOffset3D srcOffsets[2]; VkImageSubresourceLayers dstSubresource;
                 VkOffset3D dstOffsets[2]; } VkImageBlit;
typedef struct { VkImageSubresourceLayers srcSubresource; VkOffset3D srcOffset; VkImageSubresourceLayers dstSubresource;
                 VkOffset3D dstOffset; VkExtent3D extent; } VkImageCopy, VkImageResolve;
typedef struct { VkDeviceSize srcOffset, dstOffset, size; } VkBufferCopy;
typedef struct { VkDeviceSize bufferOffset; uint32_t bufferRowLength, bufferImageHeight;
                 VkImageSubresourceLayers imageSubresource; VkOffset3D imageOffset; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef union { float float32[4]; int32_t int32[4]; uint32_t uint32[4]; } VkClearColorValue;
typedef struct { float depth; uint32_t stencil; } VkClearDepthStencilValue;
typedef union { VkClearColorValue color; VkClearDepthStencilValue depthStencil; } VkClearValue;
typedef struct { uint32_t aspectMask, colorAttachment; VkClearValue clearValue; } VkClearAttachment;
typedef struct { VkRect2D rect; uint32_t baseArrayLayer, layerCount; } VkClearRect;
typedef struct { VkStructureType sType; const void *pNext; VkPipelineStageFlags2 srcStageMask; VkAccessFlags2 srcAccessMask;
                 VkPipelineStageFlags2 dstStageMask; VkAccessFlags2 dstAccessMask; } VkMemoryBarrier2;
typedef struct { VkStructureType sType; const void *pNext; VkPipelineStageFlags2 srcStageMask; VkAccessFlags2 srcAccessMask;
                 VkPipelineStageFlags2 dstStageMask; VkAccessFlags2 dstAccessMask; uint32_t srcQueue, dstQueue;
                 VkBuffer buffer; VkDeviceSize offset, size; } VkBufferMemoryBarrier2;
typedef struct { VkStructureType sType; const void *pNext; VkPipelineStageFlags2 srcStageMask; VkAccessFlags2 srcAccessMask;
                 VkPipelineStageFlags2 dstStageMask; VkAccessFlags2 dstAccessMask; VkImageLayout oldLayout, newLayout;
                 uint32_t srcQueue, dstQueue; VkImage image; VkImageSubresourceRange subresourceRange; } VkImageMemoryBarrier2;
typedef struct { VkStructureType sType; const void *pNext; uint32_t dependencyFlags, memoryBarrierCount;
                 const VkMemoryBarrier2 *pMemoryBarriers; uint32_t bufferMemoryBarrierCount;
                 const VkBufferMemoryBarrier2 *pBufferMemoryBarriers; uint32_t imageMemoryBarrierCount;
                 const VkImageMemoryBarrier2 *pImageMemoryBarriers; } VkDependencyInfo;
typedef struct { VkStructureType sType; const void *pNext; VkImageView imageView; VkImageLayout imageLayout;
                 int resolveMode; VkImageView resolveImageView; VkImageLayout resolveImageLayout; int loadOp, storeOp;
                 VkClearValue clearValue; } VkRenderingAttachmentInfo;
typedef struct { VkStructureType sType; const void *pNext; uint32_t flags; VkRect2D renderArea; uint32_t layerCount,
                 viewMask, colorAttachmentCount; const VkRenderingAttachmentInfo *pColorAttachments;
                 const VkRenderingAttachmentInfo *pDepthAttachment, *pStencilAttachment; } VkRenderingInfo;
#define VK_STRUCTURE_TYPE_RENDERING_FRAGMENT_SHADING_RATE_ATTACHMENT_INFO_KHR 1000044006
typedef struct { VkStructureType sType; const void *pNext; VkImageView imageView; VkImageLayout imageLayout;
                 struct { uint32_t width, height; } shadingRateAttachmentTexelSize; } VkRenderingFragmentShadingRateAttachmentInfoKHR;
typedef struct { VkBuffer buffer; VkDeviceSize offset, range; } VkDescriptorBufferInfo;
typedef struct { VkSampler sampler; VkImageView imageView; VkImageLayout imageLayout; } VkDescriptorImageInfo;
typedef struct { VkStructureType sType; const void *pNext; VkDescriptorSet dstSet; uint32_t dstBinding, dstArrayElement,
                 descriptorCount; VkDescriptorType descriptorType; const VkDescriptorImageInfo *pImageInfo;
                 const VkDescriptorBufferInfo *pBufferInfo; const VkBufferView *pTexelBufferView; } VkWriteDescriptorSet;
typedef struct { VkStructureType sType; void *pNext; uint32_t binding, stride; int inputRate; uint32_t divisor; }
    VkVertexInputBindingDescription2EXT;
typedef struct { VkStructureType sType; void *pNext; uint32_t location, binding; VkFormat format; uint32_t offset; }
    VkVertexInputAttributeDescription2EXT;
typedef struct { int srcColorBlendFactor, dstColorBlendFactor, colorBlendOp, srcAlphaBlendFactor, dstAlphaBlendFactor,
                 alphaBlendOp; } VkColorBlendEquationEXT;
typedef void (*PFN_vkCmdPushDescriptorSetWithTemplateKHR)(VkCommandBuffer, VkDescriptorUpdateTemplate, VkPipelineLayout,
                                                          uint32_t, const void *);
typedef void (*PFN_vkUpdateDescriptorSetWithTemplate)(VkDevice, VkDescriptorSet, VkDescriptorUpdateTemplate, const void *);
typedef void (*PFN_vkCmdPushDescriptorSetKHR)(VkCommandBuffer, VkPipelineBindPoint, VkPipelineLayout, uint32_t, uint32_t,
                                              const VkWriteDescriptorSet *);
typedef void (*PFN_vkCmdSetVertexInputEXT)(VkCommandBuffer, uint32_t, const VkVertexInputBindingDescription2EXT *, uint32_t,
                                           const VkVertexInputAttributeDescription2EXT *);
typedef void (*PFN_vkCmdSetDepthClampEnableEXT)(VkCommandBuffer, VkBool32);
typedef void (*PFN_vkCmdSetPolygonModeEXT)(VkCommandBuffer, VkPolygonMode);
typedef void (*PFN_vkCmdDrawMeshTasksEXT)(VkCommandBuffer, uint32_t, uint32_t, uint32_t);
typedef void (*PFN_vkCmdWriteBufferMarkerAMD)(VkCommandBuffer, VkPipelineStageFlagBits, VkBuffer, VkDeviceSize, uint32_t);
typedef void (*PFN_vkCmdSetCheckpointNV)(VkCommandBuffer, const void *);
typedef void (*PFN_vkCmdSetColorBlendEnableEXT)(VkCommandBuffer, uint32_t, uint32_t, const VkBool32 *);
typedef void (*PFN_vkCmdSetColorBlendEquationEXT)(VkCommandBuffer, uint32_t, uint32_t, const VkColorBlendEquationEXT *);
typedef void (*PFN_vkCmdSetColorWriteMaskEXT)(VkCommandBuffer, uint32_t, uint32_t, const VkColorComponentFlags *);
"""


def after(header: Path, line: str) -> str:
    """header's text after its line `line` (its includes)."""
    return header.read_text(encoding="utf-8").split(line + "\n", 1)[1].replace("#pragma once\n", "")


@pytest.fixture(scope="session")
def rec_types() -> str:
    """The stand-in Vulkan types, then vk_rec_int.h and vk_rec_reuse.h without their includes."""
    return (
        VK_TYPES
        + after(DEVICE / "vk_rec_int.h", '#include "vk.h"')
        + after(DEVICE / "vk_rec_reuse.h", '#include "vk.h"')
    )
